"""Smart UPI QR links, member payment claims, and 1-click Admin verification."""

from datetime import date, datetime
from decimal import Decimal
from urllib.parse import urlencode
import pymysql
from flask_babel import gettext as _

from app.db import execute, query_all, query_one, transaction
from app.services.audit_service import log_audit
from app.services.finance_service import calculate_late_fine, parse_year_month
from app.services.settings_service import get_decimal_setting


def build_upi_payment_uri(vpa, payee_name, amount, note):
    """Build a standard NPCI UPI deep-link URI for QR and mobile app launch."""
    clean_vpa = (vpa or "").strip()
    if not clean_vpa:
        return ""
    params = {
        "pa": clean_vpa,
        "pn": (payee_name or "Society Empowerment Group").strip()[:80],
        "am": f"{Decimal(str(amount)):.2f}",
        "cu": "INR",
        "tn": (note or "SEG Contribution").strip()[:50],
    }
    return f"upi://pay?{urlencode(params)}"


def get_pending_claims_count():
    """Count payment claims currently awaiting Admin verification."""
    try:
        row = query_one("SELECT COUNT(*) AS cnt FROM payment_claims WHERE status = 'PENDING'")
        return int(row["cnt"]) if row else 0
    except Exception:
        return 0


def list_claims(member_id=None, status="PENDING", limit=150):
    """List payment claims filtered by member and/or status."""
    where_parts = ["1=1"]
    params = []

    if member_id is not None:
        where_parts.append("pc.member_id = %s")
        params.append(member_id)

    status_clean = (status or "").strip().upper()
    if status_clean in ("PENDING", "APPROVED", "REJECTED"):
        where_parts.append("pc.status = %s")
        params.append(status_clean)

    params.append(limit)
    claims = query_all(
        f"""
        SELECT
            pc.*,
            m.member_code,
            m.full_name,
            m.area_or_ward,
            rm.full_name AS reviewed_by_name
        FROM payment_claims pc
        JOIN members m ON m.member_id = pc.member_id
        LEFT JOIN users ru ON ru.user_id = pc.reviewed_by
        LEFT JOIN members rm ON rm.member_id = ru.member_id
        WHERE {' AND '.join(where_parts)}
        ORDER BY
            CASE pc.status WHEN 'PENDING' THEN 0 WHEN 'REJECTED' THEN 1 ELSE 2 END,
            pc.created_at DESC,
            pc.claim_id DESC
        LIMIT %s
        """,
        tuple(params),
    )
    batch_ids = [c["claim_id"] for c in claims if c.get("is_batch")]
    if batch_ids:
        ph = ",".join(["%s"] * len(batch_ids))
        item_rows = query_all(
            f"""
            SELECT pci.*, m.member_code, m.full_name
            FROM payment_claim_items pci
            JOIN members m ON m.member_id = pci.member_id
            WHERE pci.claim_id IN ({ph})
            ORDER BY pci.item_id ASC
            """,
            tuple(batch_ids),
        )
        items_map = {}
        for it in item_rows:
            items_map.setdefault(it["claim_id"], []).append(it)
        for c in claims:
            c["batch_items"] = items_map.get(c["claim_id"], [])
    else:
        for c in claims:
            c["batch_items"] = []
    return claims


def submit_payment_claim(member_id, data, acting_user_id):
    """
    Submit a member's UPI / Bank transfer payment claim for Admin verification.
    Returns (claim_dict, errors_list).
    """
    errors = []
    member = query_one(
        "SELECT member_id, member_code, full_name, status FROM members WHERE member_id = %s",
        (member_id,),
    )
    if not member or member["status"] != "ACTIVE":
        return None, [_("Only active members can submit payment claims.")]

    for_month = parse_year_month(data.get("for_month"))
    if not for_month:
        errors.append(_("Please choose a valid month (YYYY-MM)."))
    else:
        today = date.today()
        max_advance = date(today.year + 2, today.month, 1)
        if for_month < date(2022, 1, 1) or for_month > max_advance:
            errors.append(_("Month must be between Jan 2022 and 24 months ahead."))

    raw_pay_date = (data.get("payment_date") or "").strip()
    try:
        payment_date = datetime.strptime(raw_pay_date, "%Y-%m-%d").date()
    except ValueError:
        payment_date = None
        errors.append(_("Please enter a valid payment date."))
    if payment_date and (payment_date < date(2022, 1, 1) or payment_date > date.today()):
        errors.append(_("Payment date cannot be in the future or before 2022."))

    method = (data.get("payment_method") or "UPI").strip().upper()
    if method not in ("UPI", "BANK_TRANSFER"):
        errors.append(_("Payment method for claims must be UPI or BANK_TRANSFER."))

    ref_id = (data.get("reference_id") or "").strip()
    if len(ref_id) < 4 or len(ref_id) > 60:
        errors.append(_("Please enter a valid UPI UTR / Transaction Reference ID (4 to 60 characters)."))

    notes = (data.get("notes") or "").strip() or None
    if notes and len(notes) > 255:
        errors.append(_("Note must be 255 characters or less."))

    if errors:
        return None, errors

    # Check if already PAID in contributions
    paid_row = query_one(
        "SELECT contribution_id FROM contributions WHERE member_id = %s AND for_month = %s AND status = 'PAID'",
        (member_id, for_month),
    )
    if paid_row:
        return None, [_("This month (%(month)s) is already marked PAID.", month=for_month.strftime("%b %Y"))]

    # Check if already PENDING claim for same month
    pending_row = query_one(
        "SELECT claim_id FROM payment_claims WHERE member_id = %s AND for_month = %s AND status = 'PENDING'",
        (member_id, for_month),
    )
    if pending_row:
        return None, [_("You already have a pending claim awaiting verification for %(month)s.", month=for_month.strftime("%b %Y"))]

    # Check reference ID uniqueness across both contributions and active/pending claims
    used_contrib = query_one(
        "SELECT contribution_id FROM contributions WHERE reference_id = %s AND status = 'PAID'",
        (ref_id,),
    )
    if used_contrib:
        return None, [_("Reference ID '%(ref)s' is already recorded in an approved payment.", ref=ref_id)]

    used_claim = query_one(
        "SELECT claim_id FROM payment_claims WHERE reference_id = %s AND status IN ('PENDING','APPROVED')",
        (ref_id,),
    )
    if used_claim:
        return None, [_("Reference ID '%(ref)s' has already been submitted in another claim.", ref=ref_id)]

    base_amount = get_decimal_setting("monthly_contribution")
    fine_amount, _reason = calculate_late_fine(for_month, payment_date)

    try:
        with transaction():
            res = execute(
                """
                INSERT INTO payment_claims
                    (member_id, for_month, claimed_amount, expected_fine,
                     payment_date, payment_method, reference_id, notes, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'PENDING')
                """,
                (
                    member_id,
                    for_month,
                    base_amount,
                    fine_amount,
                    payment_date,
                    method,
                    ref_id,
                    notes,
                ),
            )
            claim_id = res["lastrowid"]
            log_audit(
                user_id=acting_user_id,
                action="SUBMIT_CLAIM",
                table_name="payment_claims",
                record_id=claim_id,
                new_value={
                    "member_code": member["member_code"],
                    "for_month": str(for_month),
                    "reference_id": ref_id,
                    "claimed_amount": str(base_amount),
                    "expected_fine": str(fine_amount),
                },
            )
    except pymysql.err.IntegrityError:
        return None, [_("Duplicate pending claim or Reference ID already exists.")]

    return {
        "claim_id": claim_id,
        "for_month": for_month,
        "claimed_amount": base_amount,
        "expected_fine": fine_amount,
    }, []


def submit_batch_payment_claim(payer_member_id, data, items, acting_user_id):
    """
    Submit a multi-member UPI / Bank transfer payment claim on behalf of 1+ members.
    Example: one member pays Rs 150 for 3 members (Rs 50 each) in a single UPI transaction.
    Returns (claim_dict, errors_list).
    """
    errors = []
    payer = query_one(
        "SELECT member_id, member_code, full_name, phone, status FROM members WHERE member_id = %s",
        (payer_member_id,),
    )
    if not payer or payer["status"] != "ACTIVE":
        return None, [_("Only active members can submit payment claims.")]

    raw_pay_date = (data.get("payment_date") or "").strip()
    try:
        payment_date = datetime.strptime(raw_pay_date, "%Y-%m-%d").date()
        if payment_date < date(2022, 1, 1) or payment_date > date.today():
            errors.append(_("Payment date cannot be in the future or before 2022."))
    except ValueError:
        payment_date = None
        errors.append(_("Please enter a valid payment date."))

    method = (data.get("payment_method") or "UPI").strip().upper()
    if method not in ("UPI", "BANK_TRANSFER"):
        errors.append(_("Payment method for claims must be UPI or BANK_TRANSFER."))

    ref_id = (data.get("reference_id") or "").strip()
    if len(ref_id) < 4 or len(ref_id) > 60:
        errors.append(_("Please enter a valid UPI UTR / Transaction Reference ID (4 to 60 characters)."))

    notes = (data.get("notes") or "").strip() or None
    if notes and len(notes) > 255:
        errors.append(_("Note must be 255 characters or less."))

    if not items:
        errors.append(_("Please select at least one member and month to allocate this payment."))

    if errors:
        return None, errors

    used_contrib = query_one(
        "SELECT contribution_id FROM contributions WHERE reference_id = %s AND status = 'PAID'",
        (ref_id,),
    )
    used_tx = query_one(
        "SELECT transaction_id FROM payment_transactions WHERE reference_id = %s AND status = 'COMPLETED'",
        (ref_id,),
    )
    used_claim = query_one(
        "SELECT claim_id FROM payment_claims WHERE reference_id = %s AND status IN ('PENDING','APPROVED')",
        (ref_id,),
    )
    if used_contrib or used_tx or used_claim:
        return None, [_("Reference ID '%(ref)s' is already used by another payment or claim.", ref=ref_id)]

    base_amount = get_decimal_setting("monthly_contribution")
    today = date.today()
    max_advance = date(today.year + 2, today.month, 1)
    prepared = []
    seen = set()

    for idx, it in enumerate(items, start=1):
        try:
            mid = int(it.get("member_id") or 0)
        except (TypeError, ValueError):
            mid = 0
        m = query_one("SELECT member_id, member_code, full_name, status FROM members WHERE member_id = %s", (mid,))
        if not m or m["status"] != "ACTIVE":
            errors.append(_("Row %(n)s: Please choose an active member.", n=idx))
            continue

        fm = parse_year_month(it.get("for_month"))
        if not fm or fm < date(2022, 1, 1) or fm > max_advance:
            errors.append(_("Row %(n)s: Invalid month for %(code)s.", n=idx, code=m["member_code"]))
            continue

        if (mid, fm) in seen:
            errors.append(_("Duplicate member & month in batch: %(code)s (%(m)s).", code=m["member_code"], m=fm.strftime("%b %Y")))
            continue
        seen.add((mid, fm))

        paid_row = query_one(
            "SELECT contribution_id FROM contributions WHERE member_id = %s AND for_month = %s AND status = 'PAID'",
            (mid, fm),
        )
        if paid_row:
            errors.append(_("%(name)s (%(code)s) is already PAID for %(m)s.", name=m["full_name"], code=m["member_code"], m=fm.strftime("%b %Y")))
            continue

        fine_amt, _reason = calculate_late_fine(fm, payment_date)
        prepared.append(
            {
                "member_id": mid,
                "member_code": m["member_code"],
                "for_month": fm,
                "claimed_amount": base_amount,
                "expected_fine": fine_amt,
            }
        )

    if errors:
        return None, errors

    total_base = sum(p["claimed_amount"] for p in prepared)
    total_fine = sum(p["expected_fine"] for p in prepared)
    primary_month = prepared[0]["for_month"]

    try:
        with transaction():
            res = execute(
                """
                INSERT INTO payment_claims
                    (member_id, for_month, claimed_amount, expected_fine,
                     payment_date, payment_method, reference_id, notes, is_batch, payer_name, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, TRUE, %s, 'PENDING')
                """,
                (
                    payer_member_id,
                    primary_month,
                    total_base,
                    total_fine,
                    payment_date,
                    method,
                    ref_id,
                    notes,
                    payer["full_name"],
                ),
            )
            claim_id = res["lastrowid"]
            for p in prepared:
                execute(
                    """
                    INSERT INTO payment_claim_items
                        (claim_id, member_id, for_month, claimed_amount, expected_fine)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (claim_id, p["member_id"], p["for_month"], p["claimed_amount"], p["expected_fine"]),
                )
            log_audit(
                user_id=acting_user_id,
                action="SUBMIT_BATCH_CLAIM",
                table_name="payment_claims",
                record_id=claim_id,
                new_value={
                    "payer_code": payer["member_code"],
                    "member_count": len(prepared),
                    "reference_id": ref_id,
                    "total_amount": str(total_base + total_fine),
                },
            )
    except pymysql.err.IntegrityError:
        return None, [_("Duplicate Reference ID already exists.")]

    return {
        "claim_id": claim_id,
        "for_month": primary_month,
        "member_count": len(prepared),
        "claimed_amount": total_base,
        "expected_fine": total_fine,
    }, []


def approve_payment_claim(claim_id, admin_user_id):
    """
    1-Click Admin approval: handles both single-member claims and multi-member batch claims.
    Inserts PAID contribution(s) (+ payment_transaction + allocations for batch) atomically.
    Returns (result_dict, error_message).
    """
    try:
        with transaction():
            claim = query_one(
                """
                SELECT pc.*, m.member_code, m.full_name, m.phone AS payer_phone
                FROM payment_claims pc
                JOIN members m ON m.member_id = pc.member_id
                WHERE pc.claim_id = %s
                FOR UPDATE
                """,
                (claim_id,),
            )
            if not claim:
                return None, _("Payment claim not found.")
            if claim["status"] != "PENDING":
                return None, _("Only PENDING claims can be approved.")

            dup_ref = query_one(
                "SELECT contribution_id FROM contributions WHERE reference_id = %s AND status = 'PAID'",
                (claim["reference_id"],),
            )
            dup_tx = query_one(
                "SELECT transaction_id FROM payment_transactions WHERE reference_id = %s AND status = 'COMPLETED'",
                (claim["reference_id"],),
            )
            if dup_ref or dup_tx:
                return None, _(
                    "Reference ID '%(ref)s' is already used by an active contribution.",
                    ref=claim["reference_id"],
                )

            if claim.get("is_batch"):
                items = query_all(
                    """
                    SELECT pci.*, m.member_code, m.full_name
                    FROM payment_claim_items pci
                    JOIN members m ON m.member_id = pci.member_id
                    WHERE pci.claim_id = %s
                    ORDER BY pci.item_id ASC
                    """,
                    (claim_id,),
                )
                if not items:
                    return None, _("Batch payment claim has no member allocations.")

                from app.services.finance_service import _next_tx_code_locked
                total_amt = sum(
                    Decimal(str(it["claimed_amount"])) + Decimal(str(it["expected_fine"]))
                    for it in items
                )
                tx_code = _next_tx_code_locked(claim["payment_date"].year)
                tx_res = execute(
                    """
                    INSERT INTO payment_transactions
                        (tx_code, payer_member_id, payer_name, payer_phone, total_amount,
                         payment_date, payment_method, reference_id, notes, status, recorded_by)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'COMPLETED', %s)
                    """,
                    (
                        tx_code,
                        claim["member_id"],
                        claim.get("payer_name") or claim["full_name"],
                        claim.get("payer_phone"),
                        total_amt,
                        claim["payment_date"],
                        claim["payment_method"],
                        claim["reference_id"],
                        claim["notes"],
                        admin_user_id,
                    ),
                )
                transaction_id = tx_res["lastrowid"]
                first_cid = None
                total_fines = Decimal("0.00")

                for it in items:
                    dup_m = query_one(
                        "SELECT contribution_id FROM contributions WHERE member_id = %s AND for_month = %s AND status = 'PAID'",
                        (it["member_id"], it["for_month"]),
                    )
                    if dup_m:
                        return None, _(
                            "%(name)s already has a PAID contribution for %(month)s.",
                            name=it["full_name"],
                            month=it["for_month"].strftime("%b %Y"),
                        )
                    amt = Decimal(str(it["claimed_amount"]))
                    f_amt, f_reason = calculate_late_fine(it["for_month"], claim["payment_date"])
                    total_fines += f_amt
                    c_res = execute(
                        """
                        INSERT INTO contributions
                            (member_id, for_month, amount, payment_date, payment_method, reference_id,
                             payment_transaction_id, remarks, status, recorded_by)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'PAID', %s)
                        """,
                        (
                            it["member_id"],
                            it["for_month"],
                            amt,
                            claim["payment_date"],
                            claim["payment_method"],
                            claim["reference_id"],
                            transaction_id,
                            f"Approved batch claim ({tx_code})",
                            admin_user_id,
                        ),
                    )
                    cid = c_res["lastrowid"]
                    if first_cid is None:
                        first_cid = cid
                    if f_amt > 0:
                        execute(
                            "INSERT INTO fines (contribution_id, amount, reason, status) VALUES (%s, %s, %s, 'ACTIVE')",
                            (cid, f_amt, f_reason),
                        )
                    execute(
                        """
                        INSERT INTO contribution_allocations
                            (transaction_id, contribution_id, member_id, allocated_amount, fine_amount)
                        VALUES (%s, %s, %s, %s, %s)
                        """,
                        (transaction_id, cid, it["member_id"], amt, f_amt),
                    )
                    execute(
                        "UPDATE payment_claim_items SET contribution_id = %s WHERE item_id = %s",
                        (cid, it["item_id"]),
                    )

                execute(
                    """
                    UPDATE payment_claims
                    SET status = 'APPROVED',
                        contribution_id = %s,
                        reviewed_by = %s,
                        reviewed_at = NOW()
                    WHERE claim_id = %s
                    """,
                    (first_cid, admin_user_id, claim_id),
                )
                log_audit(
                    user_id=admin_user_id,
                    action="APPROVE_BATCH_CLAIM",
                    table_name="payment_claims",
                    record_id=claim_id,
                    old_value={"status": "PENDING"},
                    new_value={"status": "APPROVED", "transaction_id": transaction_id, "tx_code": tx_code},
                )
                return {
                    "claim_id": claim_id,
                    "contribution_id": first_cid,
                    "transaction_id": transaction_id,
                    "member_code": claim["member_code"],
                    "full_name": claim["full_name"],
                    "for_month": claim["for_month"],
                    "amount": Decimal(str(claim["claimed_amount"])),
                    "fine_amount": total_fines,
                }, None

            dup_month = query_one(
                "SELECT contribution_id FROM contributions WHERE member_id = %s AND for_month = %s AND status = 'PAID'",
                (claim["member_id"], claim["for_month"]),
            )
            if dup_month:
                return None, _(
                    "%(name)s already has a PAID contribution for %(month)s.",
                    name=claim["full_name"],
                    month=claim["for_month"].strftime("%b %Y"),
                )

            amount = Decimal(str(claim["claimed_amount"]))
            fine_amount, fine_reason = calculate_late_fine(
                claim["for_month"], claim["payment_date"]
            )

            c_res = execute(
                """
                INSERT INTO contributions
                    (member_id, for_month, amount, payment_date, payment_method, reference_id, status, recorded_by)
                VALUES (%s, %s, %s, %s, %s, %s, 'PAID', %s)
                """,
                (
                    claim["member_id"],
                    claim["for_month"],
                    amount,
                    claim["payment_date"],
                    claim["payment_method"],
                    claim["reference_id"],
                    admin_user_id,
                ),
            )
            contribution_id = c_res["lastrowid"]

            if fine_amount > 0:
                execute(
                    """
                    INSERT INTO fines (contribution_id, amount, reason, status)
                    VALUES (%s, %s, %s, 'ACTIVE')
                    """,
                    (contribution_id, fine_amount, fine_reason),
                )

            execute(
                """
                UPDATE payment_claims
                SET status = 'APPROVED',
                    contribution_id = %s,
                    reviewed_by = %s,
                    reviewed_at = NOW()
                WHERE claim_id = %s
                """,
                (contribution_id, admin_user_id, claim_id),
            )
            log_audit(
                user_id=admin_user_id,
                action="APPROVE_CLAIM",
                table_name="payment_claims",
                record_id=claim_id,
                old_value={"status": "PENDING"},
                new_value={"status": "APPROVED", "contribution_id": contribution_id},
            )
    except pymysql.err.IntegrityError:
        return None, _("Could not approve claim due to a duplicate month or reference ID.")

    return {
        "claim_id": claim_id,
        "contribution_id": contribution_id,
        "member_code": claim["member_code"],
        "full_name": claim["full_name"],
        "for_month": claim["for_month"],
        "amount": amount,
        "fine_amount": fine_amount,
    }, None


def reject_payment_claim(claim_id, reason, admin_user_id):
    """Reject a PENDING payment claim with a written explanation."""
    reason_clean = (reason or "").strip()
    if len(reason_clean) < 5:
        return _("Please enter a clear reason (at least 5 characters) for rejecting this claim.")
    if len(reason_clean) > 255:
        reason_clean = reason_clean[:255]

    with transaction():
        claim = query_one(
            "SELECT claim_id, status FROM payment_claims WHERE claim_id = %s FOR UPDATE",
            (claim_id,),
        )
        if not claim:
            return _("Payment claim not found.")
        if claim["status"] != "PENDING":
            return _("Only PENDING claims can be rejected.")

        execute(
            """
            UPDATE payment_claims
            SET status = 'REJECTED',
                reviewed_by = %s,
                review_note = %s,
                reviewed_at = NOW()
            WHERE claim_id = %s
            """,
            (admin_user_id, reason_clean, claim_id),
        )
        log_audit(
            user_id=admin_user_id,
            action="REJECT_CLAIM",
            table_name="payment_claims",
            record_id=claim_id,
            old_value={"status": "PENDING"},
            new_value={"status": "REJECTED", "review_note": reason_clean},
        )
    return None
