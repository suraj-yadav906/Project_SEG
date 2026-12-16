"""Single source of truth for SEG financial calculations, dues, contributions, and reversals."""

from calendar import monthrange
from datetime import date, datetime
from decimal import Decimal
import pymysql
from flask_babel import gettext as _

from app.db import execute, query_all, query_one, transaction
from app.services.settings_service import (
    get_decimal_setting,
    get_int_setting,
    get_setting,
)


def first_day_of_month(d):
    """Return a date normalized to the 1st of its month."""
    return date(d.year, d.month, 1)


def parse_year_month(raw_ym):
    """Parse 'YYYY-MM' or 'YYYY-MM-01' into a date(year, month, 1)."""
    text = (raw_ym or "").strip()
    if not text:
        return None
    if len(text) == 7:
        text = f"{text}-01"
    try:
        parsed = datetime.strptime(text, "%Y-%m-%d").date()
        return date(parsed.year, parsed.month, 1)
    except ValueError:
        return None


def iter_months(start_month, end_month):
    """Yield YYYY-MM-01 dates inclusively from start_month through end_month."""
    cur = first_day_of_month(start_month)
    end = first_day_of_month(end_month)
    while cur <= end:
        yield cur
        if cur.month == 12:
            cur = date(cur.year + 1, 1, 1)
        else:
            cur = date(cur.year, cur.month + 1, 1)


def get_dues_start_month():
    """Read configurable dues_start_month from settings (YYYY-MM-01)."""
    raw = get_setting("dues_start_month", "2026-01-01")
    parsed = parse_year_month(raw)
    return parsed or date(2026, 1, 1)


def calculate_late_fine(for_month, payment_date):
    """
    Calculate flat late fine from settings if payment_date is after cut-off day.
    Advance payments and payments on or before the cut-off day incur Rs 0 fine.
    """
    after_day = get_int_setting("late_fine_after_day")
    fine_amount = get_decimal_setting("late_fine_amount")
    last_day = monthrange(for_month.year, for_month.month)[1]
    cutoff_day = min(max(1, after_day), last_day)
    cutoff_date = date(for_month.year, for_month.month, cutoff_day)

    if payment_date > cutoff_date and fine_amount > 0:
        return fine_amount, _(
            "Payment received after day %(day)s of %(month)s",
            day=cutoff_day,
            month=for_month.strftime("%b %Y"),
        )
    return Decimal("0.00"), None


def get_financial_summary():
    """
    Return community totals directly from v_financial_summary.
    Available Balance = Total Recorded Income (contributions + fines + external donations + other income) - Total Expenses.
    """
    row = query_one("SELECT * FROM v_financial_summary")
    if not row:
        return {
            "total_contributions": Decimal("0.00"),
            "total_fines": Decimal("0.00"),
            "total_external_donations": Decimal("0.00"),
            "total_other_income": Decimal("0.00"),
            "total_income": Decimal("0.00"),
            "total_expenses": Decimal("0.00"),
            "available_balance": Decimal("0.00"),
        }
    return row


def get_member_pending_dues(member, as_of_date=None):
    """
    Calculate pending months and amount for one member (never stored).
    Starts from max(member registration month, dues_start_month).
    INACTIVE members do not accrue ongoing dues.
    """
    if not member or member.get("status") != "ACTIVE":
        return {
            "pending_months": [],
            "pending_count": 0,
            "pending_amount": Decimal("0.00"),
        }

    today = as_of_date or date.today()
    reg_date = member["registration_date"]
    if isinstance(reg_date, str):
        reg_date = datetime.strptime(reg_date[:10], "%Y-%m-%d").date()

    dues_floor = get_dues_start_month()
    start_month = max(first_day_of_month(reg_date), dues_floor)
    end_month = first_day_of_month(today)

    if start_month > end_month:
        return {
            "pending_months": [],
            "pending_count": 0,
            "pending_amount": Decimal("0.00"),
        }

    paid_rows = query_all(
        """
        SELECT for_month
        FROM contributions
        WHERE member_id = %s AND status = 'PAID'
        """,
        (member["member_id"],),
    )
    paid_set = {first_day_of_month(r["for_month"]) for r in paid_rows}

    pending_months = [m for m in iter_months(start_month, end_month) if m not in paid_set]
    unit_amount = get_decimal_setting("monthly_contribution")
    return {
        "pending_months": pending_months,
        "pending_count": len(pending_months),
        "pending_amount": unit_amount * len(pending_months),
    }


def get_all_pending_dues(q="", ward="", as_of_date=None):
    """Calculate pending dues across all ACTIVE members for Admin views and totals."""
    today = as_of_date or date.today()
    dues_floor = get_dues_start_month()
    end_month = first_day_of_month(today)
    unit_amount = get_decimal_setting("monthly_contribution")

    where_parts = ["m.status = 'ACTIVE'"]
    params = []
    if q:
        like_val = f"%{q.strip()}%"
        where_parts.append("(m.member_code LIKE %s OR m.full_name LIKE %s)")
        params.extend([like_val, like_val])
    if ward:
        where_parts.append("m.area_or_ward = %s")
        params.append(ward.strip())

    joined = query_all(
        f"""
        SELECT
            m.member_id,
            m.member_code,
            m.full_name,
            m.area_or_ward,
            m.registration_date,
            m.status,
            c.for_month AS paid_month
        FROM members m
        LEFT JOIN contributions c
            ON c.member_id = m.member_id
           AND c.status = 'PAID'
        WHERE {' AND '.join(where_parts)}
        ORDER BY m.member_code ASC
        """,
        tuple(params),
    )

    members = []
    seen_members = {}
    paid_by_member = {}
    for row in joined:
        mid = row["member_id"]
        if mid not in seen_members:
            seen_members[mid] = row
            members.append(row)
        if row["paid_month"] is not None:
            paid_by_member.setdefault(mid, set()).add(
                first_day_of_month(row["paid_month"])
            )

    dues_list = []
    total_pending_months = 0
    total_pending_amount = Decimal("0.00")

    for m in members:
        reg_date = m["registration_date"]
        if isinstance(reg_date, str):
            reg_date = datetime.strptime(reg_date[:10], "%Y-%m-%d").date()
        start_month = max(first_day_of_month(reg_date), dues_floor)
        if start_month > end_month:
            continue
        paid_set = paid_by_member.get(m["member_id"], set())
        pending_months = [mth for mth in iter_months(start_month, end_month) if mth not in paid_set]
        if pending_months:
            amt = unit_amount * len(pending_months)
            total_pending_months += len(pending_months)
            total_pending_amount += amt
            dues_list.append(
                {
                    "member_id": m["member_id"],
                    "member_code": m["member_code"],
                    "full_name": m["full_name"],
                    "area_or_ward": m["area_or_ward"],
                    "pending_months": pending_months,
                    "pending_count": len(pending_months),
                    "pending_amount": amt,
                }
            )

    return {
        "rows": dues_list,
        "total_pending_months": total_pending_months,
        "total_pending_amount": total_pending_amount,
    }


def record_contribution(data, recorded_by_user_id):
    """
    Validate and record a monthly contribution + automatic late fine atomically.
    Returns (result_dict, errors_list).
    """
    errors = []
    try:
        member_id = int(data.get("member_id") or 0)
    except (TypeError, ValueError):
        member_id = 0

    member = query_one(
        "SELECT member_id, member_code, full_name, status FROM members WHERE member_id = %s",
        (member_id,),
    )
    if not member:
        errors.append(_("Please select a valid member."))

    for_month = parse_year_month(data.get("for_month"))
    if not for_month:
        errors.append(_("Please choose a valid contribution month (YYYY-MM)."))
    else:
        today = date.today()
        max_advance = date(today.year + 2, today.month, 1)
        if for_month < date(2022, 1, 1) or for_month > max_advance:
            errors.append(_("Contribution month must be between Jan 2022 and 24 months ahead."))

    raw_pay_date = (data.get("payment_date") or "").strip()
    try:
        payment_date = datetime.strptime(raw_pay_date, "%Y-%m-%d").date()
    except ValueError:
        payment_date = None
        errors.append(_("Please enter a valid payment date."))

    if payment_date and (payment_date < date(2022, 1, 1) or payment_date > date.today()):
        errors.append(_("Payment date cannot be in the future or before 2022."))

    method = (data.get("payment_method") or "").strip().upper()
    if method not in ("CASH", "UPI", "BANK_TRANSFER"):
        errors.append(_("Invalid payment method selected."))

    ref_id = (data.get("reference_id") or "").strip() or None
    is_historical = str(data.get("is_historical") or "").lower() in ("1", "true", "on", "yes")
    historical_source = (data.get("historical_source") or "").strip() or None
    remarks = (data.get("remarks") or "").strip() or None

    if method == "CASH":
        ref_id = None
    elif method in ("UPI", "BANK_TRANSFER") and not ref_id:
        errors.append(_("Reference / Transaction ID is required for UPI and Bank Transfer payments."))
    elif ref_id and len(ref_id) > 60:
        errors.append(_("Reference ID must be 60 characters or less."))

    if is_historical and not historical_source:
        errors.append(_("Please enter the supporting register/receipt source for verified historical records."))
    if historical_source and len(historical_source) > 150:
        errors.append(_("Historical source must be 150 characters or less."))
    if remarks and len(remarks) > 255:
        errors.append(_("Remarks must be 255 characters or less."))

    if errors:
        return None, errors

    # Friendly pre-check for duplicate active month
    dup_month = query_one(
        """
        SELECT contribution_id
        FROM contributions
        WHERE member_id = %s AND for_month = %s AND status = 'PAID'
        """,
        (member_id, for_month),
    )
    if dup_month:
        return None, [
            _(
                "%(name)s (%(code)s) has already paid for %(month)s. Reverse the earlier entry first if it was a mistake.",
                name=member["full_name"],
                code=member["member_code"],
                month=for_month.strftime("%b %Y"),
            )
        ]

    if ref_id:
        dup_ref = query_one(
            """
            SELECT contribution_id
            FROM contributions
            WHERE reference_id = %s AND status = 'PAID'
            """,
            (ref_id,),
        )
        dup_tx = query_one(
            """
            SELECT transaction_id
            FROM payment_transactions
            WHERE reference_id = %s AND status = 'COMPLETED'
            """,
            (ref_id,),
        )
        if dup_ref or dup_tx:
            return None, [
                _("Reference ID '%(ref)s' is already used by another active payment.", ref=ref_id)
            ]

    amount = get_decimal_setting("monthly_contribution")
    if is_historical:
        fine_amount = Decimal("0.00")
        fine_reason = None
    else:
        fine_amount, fine_reason = calculate_late_fine(for_month, payment_date)

    try:
        with transaction():
            res = execute(
                """
                INSERT INTO contributions
                    (member_id, for_month, amount, payment_date, payment_method, reference_id,
                     is_historical, historical_source, remarks, status, recorded_by)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'PAID', %s)
                """,
                (
                    member_id,
                    for_month,
                    amount,
                    payment_date,
                    method,
                    ref_id,
                    is_historical,
                    historical_source,
                    remarks,
                    recorded_by_user_id,
                ),
            )
            contribution_id = res["lastrowid"]

            if fine_amount > 0:
                execute(
                    """
                    INSERT INTO fines (contribution_id, amount, reason, status)
                    VALUES (%s, %s, %s, 'ACTIVE')
                    """,
                    (contribution_id, fine_amount, fine_reason),
                )
    except pymysql.err.IntegrityError as exc:
        msg = str(exc)
        if "uq_member_active_month" in msg:
            return None, [
                _(
                    "%(name)s (%(code)s) has already paid for %(month)s.",
                    name=member["full_name"],
                    code=member["member_code"],
                    month=for_month.strftime("%b %Y"),
                )
            ]
        if "uq_contribution_active_reference" in msg:
            return None, [
                _("Reference ID '%(ref)s' is already used by another active payment.", ref=ref_id)
            ]
        return None, [_("Payment could not be saved due to a database rule violation.")]

    return {
        "contribution_id": contribution_id,
        "member_code": member["member_code"],
        "full_name": member["full_name"],
        "for_month": for_month,
        "amount": amount,
        "fine_amount": fine_amount,
    }, []


def reverse_contribution(contribution_id, reason, admin_user_id):
    """
    Reverse a PAID contribution and insert a reversal record in one atomic transaction.
    Database trigger trg_contributions_reverse_fine automatically reverses any linked fine.
    """
    reason_clean = (reason or "").strip()
    if len(reason_clean) < 5:
        return _("Please enter a clear written reason (at least 5 characters) for reversing this payment.")

    row = query_one(
        "SELECT contribution_id, status FROM contributions WHERE contribution_id = %s",
        (contribution_id,),
    )
    if not row:
        return _("Contribution record not found.")
    if row["status"] == "REVERSED":
        return _("This contribution has already been reversed.")

    with transaction():
        execute(
            """
            INSERT INTO reversals (contribution_id, reason, reversed_by)
            VALUES (%s, %s, %s)
            """,
            (contribution_id, reason_clean, admin_user_id),
        )
        execute(
            """
            UPDATE contributions
            SET status = 'REVERSED'
            WHERE contribution_id = %s
            """,
            (contribution_id,),
        )
    return None


def list_contributions_filtered(member_id=None, month_str="", status="", q="", year=None, historical="", limit=100):
    """List contributions with fine, batch transaction, historical, and reversal metadata."""
    where_parts = ["1=1"]
    params = []

    if member_id is not None:
        where_parts.append("c.member_id = %s")
        params.append(member_id)

    parsed_month = parse_year_month(month_str) if month_str else None
    if parsed_month:
        where_parts.append("c.for_month = %s")
        params.append(parsed_month)

    if year:
        where_parts.append("YEAR(c.for_month) = %s")
        params.append(int(year))

    if historical == "1":
        where_parts.append("c.is_historical = TRUE")
    elif historical == "0":
        where_parts.append("c.is_historical = FALSE")

    status_clean = (status or "").strip().upper()
    if status_clean in ("PAID", "REVERSED"):
        where_parts.append("c.status = %s")
        params.append(status_clean)

    q_clean = (q or "").strip()
    if q_clean:
        like_val = f"%{q_clean}%"
        where_parts.append(
            "(m.member_code LIKE %s OR m.full_name LIKE %s OR COALESCE(c.reference_id, '') LIKE %s OR COALESCE(pt.tx_code, '') LIKE %s)"
        )
        params.extend([like_val, like_val, like_val, like_val])

    params.append(limit)
    return query_all(
        f"""
        SELECT
            c.contribution_id,
            c.member_id,
            m.member_code,
            m.full_name,
            c.for_month,
            c.amount,
            COALESCE(f.amount, 0.00) AS fine_amount,
            f.status AS fine_status,
            c.payment_date,
            c.payment_method,
            c.reference_id,
            c.payment_transaction_id,
            pt.tx_code,
            pt.payer_name,
            c.is_historical,
            c.historical_source,
            c.remarks,
            c.status,
            c.created_at,
            rm.full_name AS recorded_by_name,
            rev.reason AS reversal_reason,
            rev.reversed_at
        FROM contributions c
        JOIN members m ON m.member_id = c.member_id
        JOIN users ru ON ru.user_id = c.recorded_by
        JOIN members rm ON rm.member_id = ru.member_id
        LEFT JOIN payment_transactions pt ON pt.transaction_id = c.payment_transaction_id
        LEFT JOIN fines f ON f.contribution_id = c.contribution_id
        LEFT JOIN reversals rev ON rev.contribution_id = c.contribution_id
        WHERE {' AND '.join(where_parts)}
        ORDER BY c.payment_date DESC, c.contribution_id DESC
        LIMIT %s
        """,
        tuple(params),
    )


def get_contribution_receipt(contribution_id):
    """Fetch full details for printing a contribution receipt."""
    return query_one(
        """
        SELECT
            c.contribution_id,
            c.member_id,
            m.member_code,
            m.full_name,
            m.fathers_name,
            m.area_or_ward,
            c.for_month,
            c.amount,
            COALESCE(f.amount, 0.00) AS fine_amount,
            f.reason AS fine_reason,
            f.status AS fine_status,
            c.payment_date,
            c.payment_method,
            c.reference_id,
            c.payment_transaction_id,
            pt.tx_code,
            pt.payer_name,
            c.is_historical,
            c.historical_source,
            c.remarks,
            c.status,
            c.created_at,
            rm.full_name AS recorded_by_name,
            rm.member_code AS recorded_by_code,
            rev.reason AS reversal_reason,
            rev.reversed_at
        FROM contributions c
        JOIN members m ON m.member_id = c.member_id
        JOIN users ru ON ru.user_id = c.recorded_by
        JOIN members rm ON rm.member_id = ru.member_id
        LEFT JOIN payment_transactions pt ON pt.transaction_id = c.payment_transaction_id
        LEFT JOIN fines f ON f.contribution_id = c.contribution_id
        LEFT JOIN reversals rev ON rev.contribution_id = c.contribution_id
        WHERE c.contribution_id = %s
        """,
        (contribution_id,),
    )


def _next_tx_code_locked(year):
    """Generate sequential TXN-YYYY-NNNN code inside an active transaction."""
    prefix = f"TXN-{year}-"
    row = query_one(
        """
        SELECT tx_code
        FROM payment_transactions
        WHERE tx_code LIKE %s
        ORDER BY CAST(SUBSTRING_INDEX(tx_code, '-', -1) AS UNSIGNED) DESC
        LIMIT 1
        FOR UPDATE
        """,
        (f"{prefix}%",),
    )
    if not row:
        return f"{prefix}0001"
    last_num = int(row["tx_code"].split("-")[-1])
    return f"{prefix}{last_num + 1:04d}"


def record_multi_member_contribution(data, items, recorded_by_user_id):
    """
    Record one combined payment made on behalf of one or more members (e.g., Rs 150 for 3 members).
    Allocates Rs 50 (+ applicable fine) to each individual member atomically.
    Returns (transaction_dict, errors_list).
    """
    errors = []
    payer_name = (data.get("payer_name") or "").strip()
    payer_phone = (data.get("payer_phone") or "").strip() or None
    raw_payer_member = (data.get("payer_member_id") or "").strip()
    payer_member_id = None
    if raw_payer_member:
        try:
            payer_member_id = int(raw_payer_member)
            pm = query_one("SELECT member_id, full_name, phone FROM members WHERE member_id = %s", (payer_member_id,))
            if not pm:
                errors.append(_("Selected payer member was not found."))
            else:
                if not payer_name:
                    payer_name = pm["full_name"]
                if not payer_phone:
                    payer_phone = pm["phone"]
        except ValueError:
            errors.append(_("Invalid payer member selection."))

    if len(payer_name) < 2 or len(payer_name) > 100:
        errors.append(_("Payer name must be between 2 and 100 characters."))

    raw_pay_date = (data.get("payment_date") or "").strip()
    try:
        payment_date = datetime.strptime(raw_pay_date, "%Y-%m-%d").date()
        if payment_date < date(2022, 1, 1) or payment_date > date.today():
            errors.append(_("Payment date cannot be in the future or before 2022."))
    except ValueError:
        payment_date = None
        errors.append(_("Please enter a valid payment date."))

    method = (data.get("payment_method") or "CASH").strip().upper()
    if method not in ("CASH", "UPI", "BANK_TRANSFER"):
        errors.append(_("Invalid payment method selected."))

    ref_id = (data.get("reference_id") or "").strip() or None
    if method == "CASH":
        ref_id = None
    elif method in ("UPI", "BANK_TRANSFER") and not ref_id:
        errors.append(_("Reference / Transaction ID is required for UPI and Bank Transfer payments."))
    elif ref_id and len(ref_id) > 60:
        errors.append(_("Reference ID must be 60 characters or less."))

    is_historical = str(data.get("is_historical") or "").lower() in ("1", "true", "on", "yes")
    historical_source = (data.get("historical_source") or "").strip() or None
    notes = (data.get("notes") or "").strip() or None
    if is_historical and not historical_source:
        errors.append(_("Please enter the supporting register/receipt source for verified historical records."))

    if not items:
        errors.append(_("Please select at least one member allocation."))

    if errors:
        return None, errors

    if ref_id:
        dup_ref = query_one(
            "SELECT contribution_id FROM contributions WHERE reference_id = %s AND status = 'PAID'",
            (ref_id,),
        )
        dup_tx = query_one(
            "SELECT transaction_id FROM payment_transactions WHERE reference_id = %s AND status = 'COMPLETED'",
            (ref_id,),
        )
        if dup_ref or dup_tx:
            return None, [_("Reference ID '%(ref)s' is already used by another active payment.", ref=ref_id)]

    unit_amount = get_decimal_setting("monthly_contribution")
    prepared_items = []
    seen_pairs = set()
    today = date.today()
    max_advance = date(today.year + 2, today.month, 1)

    for idx, item in enumerate(items, start=1):
        try:
            mid = int(item.get("member_id") or 0)
        except (TypeError, ValueError):
            mid = 0
        m = query_one(
            "SELECT member_id, member_code, full_name, status FROM members WHERE member_id = %s",
            (mid,),
        )
        if not m:
            errors.append(_("Row %(n)s: Invalid member selected.", n=idx))
            continue

        fm = parse_year_month(item.get("for_month"))
        if not fm or fm < date(2022, 1, 1) or fm > max_advance:
            errors.append(_("Row %(n)s: Invalid month for %(code)s.", n=idx, code=m["member_code"]))
            continue

        pair = (mid, fm)
        if pair in seen_pairs:
            errors.append(
                _("Duplicate entry in batch for %(code)s (%(month)s).", code=m["member_code"], month=fm.strftime("%b %Y"))
            )
            continue
        seen_pairs.add(pair)

        existing = query_one(
            "SELECT contribution_id FROM contributions WHERE member_id = %s AND for_month = %s AND status = 'PAID'",
            (mid, fm),
        )
        if existing:
            errors.append(
                _("%(name)s (%(code)s) has already paid for %(month)s.", name=m["full_name"], code=m["member_code"], month=fm.strftime("%b %Y"))
            )
            continue

        if is_historical:
            fine_amt, fine_reason = Decimal("0.00"), None
        else:
            fine_amt, fine_reason = calculate_late_fine(fm, payment_date)

        prepared_items.append(
            {
                "member_id": mid,
                "member_code": m["member_code"],
                "full_name": m["full_name"],
                "for_month": fm,
                "amount": unit_amount,
                "fine_amount": fine_amt,
                "fine_reason": fine_reason,
            }
        )

    if errors:
        return None, errors

    total_amount = sum(it["amount"] + it["fine_amount"] for it in prepared_items)

    try:
        with transaction():
            tx_code = _next_tx_code_locked(payment_date.year)
            tx_res = execute(
                """
                INSERT INTO payment_transactions
                    (tx_code, payer_member_id, payer_name, payer_phone, total_amount,
                     payment_date, payment_method, reference_id, is_historical,
                     historical_source, notes, status, recorded_by)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'COMPLETED', %s)
                """,
                (
                    tx_code,
                    payer_member_id,
                    payer_name,
                    payer_phone,
                    total_amount,
                    payment_date,
                    method,
                    ref_id,
                    is_historical,
                    historical_source,
                    notes,
                    recorded_by_user_id,
                ),
            )
            transaction_id = tx_res["lastrowid"]

            created_contributions = []
            for it in prepared_items:
                c_res = execute(
                    """
                    INSERT INTO contributions
                        (member_id, for_month, amount, payment_date, payment_method, reference_id,
                         payment_transaction_id, is_historical, historical_source, remarks, status, recorded_by)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'PAID', %s)
                    """,
                    (
                        it["member_id"],
                        it["for_month"],
                        it["amount"],
                        payment_date,
                        method,
                        ref_id,
                        transaction_id,
                        is_historical,
                        historical_source,
                        f"Paid by {payer_name} ({tx_code})",
                        recorded_by_user_id,
                    ),
                )
                cid = c_res["lastrowid"]
                if it["fine_amount"] > 0:
                    execute(
                        "INSERT INTO fines (contribution_id, amount, reason, status) VALUES (%s, %s, %s, 'ACTIVE')",
                        (cid, it["fine_amount"], it["fine_reason"]),
                    )
                execute(
                    """
                    INSERT INTO contribution_allocations
                        (transaction_id, contribution_id, member_id, allocated_amount, fine_amount)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (transaction_id, cid, it["member_id"], it["amount"], it["fine_amount"]),
                )
                created_contributions.append({**it, "contribution_id": cid})
    except pymysql.err.IntegrityError:
        return None, [_("Could not save batch payment due to a duplicate month or reference ID.")]

    return {
        "transaction_id": transaction_id,
        "tx_code": tx_code,
        "payer_name": payer_name,
        "total_amount": total_amount,
        "allocations": created_contributions,
    }, []


def get_payment_transaction_detail(transaction_id):
    """Fetch a multi-member payment transaction and its member-wise allocations."""
    tx = query_one(
        """
        SELECT
            pt.*,
            pm.member_code AS payer_member_code,
            rm.full_name AS recorded_by_name
        FROM payment_transactions pt
        LEFT JOIN members pm ON pm.member_id = pt.payer_member_id
        JOIN users ru ON ru.user_id = pt.recorded_by
        JOIN members rm ON rm.member_id = ru.member_id
        WHERE pt.transaction_id = %s
        """,
        (transaction_id,),
    )
    if not tx:
        return None
    allocations = query_all(
        """
        SELECT
            ca.*,
            m.member_code,
            m.full_name,
            c.for_month,
            c.status AS contribution_status
        FROM contribution_allocations ca
        JOIN members m ON m.member_id = ca.member_id
        JOIN contributions c ON c.contribution_id = ca.contribution_id
        WHERE ca.transaction_id = %s
        ORDER BY ca.allocation_id ASC
        """,
        (transaction_id,),
    )
    tx["allocations"] = allocations
    return tx


def list_payment_transactions(limit=100):
    """List recent multi-member payment transactions with member count."""
    return query_all(
        """
        SELECT
            pt.*,
            pm.member_code AS payer_member_code,
            COUNT(ca.allocation_id) AS member_count,
            rm.full_name AS recorded_by_name
        FROM payment_transactions pt
        LEFT JOIN members pm ON pm.member_id = pt.payer_member_id
        LEFT JOIN contribution_allocations ca ON ca.transaction_id = pt.transaction_id
        JOIN users ru ON ru.user_id = pt.recorded_by
        JOIN members rm ON rm.member_id = ru.member_id
        GROUP BY pt.transaction_id
        ORDER BY pt.payment_date DESC, pt.transaction_id DESC
        LIMIT %s
        """,
        (limit,),
    )


def reverse_payment_transaction(transaction_id, reason, admin_user_id):
    """Reverse an entire multi-member payment transaction and all active child contributions."""
    reason_clean = (reason or "").strip()
    if len(reason_clean) < 5:
        return _("Please enter a clear written reason (at least 5 characters) to reverse this transaction.")
    with transaction():
        tx = query_one(
            "SELECT transaction_id, status FROM payment_transactions WHERE transaction_id = %s FOR UPDATE",
            (transaction_id,),
        )
        if not tx:
            return _("Payment transaction not found.")
        if tx["status"] == "REVERSED":
            return _("This payment transaction has already been reversed.")

        children = query_all(
            "SELECT contribution_id, status FROM contributions WHERE payment_transaction_id = %s",
            (transaction_id,),
        )
        for ch in children:
            if ch["status"] == "PAID":
                execute(
                    "INSERT INTO reversals (contribution_id, reason, reversed_by) VALUES (%s, %s, %s)",
                    (ch["contribution_id"], f"Batch reversal: {reason_clean}", admin_user_id),
                )
                execute(
                    "UPDATE contributions SET status = 'REVERSED' WHERE contribution_id = %s",
                    (ch["contribution_id"],),
                )
        execute(
            "UPDATE payment_transactions SET status = 'REVERSED' WHERE transaction_id = %s",
            (transaction_id,),
        )
    return None


def record_historical_member_months(data, recorded_by_user_id):
    """
    Record verified historical monthly contributions for one member across a month range
    (e.g., Oct 2022 through Nov 2026) in one atomic transaction with zero late fines.
    Skips months already marked PAID and records remaining months cleanly.
    """
    errors = []
    try:
        member_id = int(data.get("member_id") or 0)
    except (TypeError, ValueError):
        member_id = 0

    member = query_one(
        "SELECT member_id, member_code, full_name, status FROM members WHERE member_id = %s",
        (member_id,),
    )
    if not member:
        errors.append(_("Please select a valid member."))

    start_month = parse_year_month(data.get("from_month"))
    end_month = parse_year_month(data.get("to_month"))
    if not start_month or not end_month:
        errors.append(_("Please select valid From Month and To Month values."))
    else:
        if start_month < date(2022, 10, 1):
            errors.append(_("Historical society collection start month cannot be before October 2022."))
        if start_month > end_month:
            errors.append(_("From Month must be earlier than or equal to To Month."))

    raw_pay_date = (data.get("payment_date") or "").strip()
    try:
        payment_date = datetime.strptime(raw_pay_date, "%Y-%m-%d").date()
        if payment_date < date(2022, 10, 1) or payment_date > date.today():
            errors.append(_("Collection date must be between 2022-10-01 and today."))
    except ValueError:
        payment_date = None
        errors.append(_("Please enter a valid collection record date."))

    method = (data.get("payment_method") or "CASH").strip().upper()
    if method not in ("CASH", "UPI", "BANK_TRANSFER"):
        errors.append(_("Invalid payment method."))

    ref_id = (data.get("reference_id") or "").strip() or None
    if method == "CASH":
        ref_id = None
    elif method in ("UPI", "BANK_TRANSFER") and not ref_id:
        errors.append(_("Reference / Transaction ID is required for UPI and Bank Transfer."))

    historical_source = (data.get("historical_source") or "").strip()
    if not historical_source:
        errors.append(_("Please enter the supporting register or passbook source for this historical entry."))

    if errors:
        return None, errors

    months_list = list(iter_months(start_month, end_month))
    if len(months_list) > 120:
        return None, [_("Please record up to 120 months per submission.")]

    if ref_id:
        dup_ref = query_one(
            "SELECT contribution_id FROM contributions WHERE reference_id = %s AND status = 'PAID'",
            (ref_id,),
        )
        dup_tx = query_one(
            "SELECT transaction_id FROM payment_transactions WHERE reference_id = %s AND status = 'COMPLETED'",
            (ref_id,),
        )
        if dup_ref or dup_tx:
            return None, [_("Reference ID '%(ref)s' is already used by another active payment.", ref=ref_id)]

    paid_rows = query_all(
        "SELECT for_month FROM contributions WHERE member_id = %s AND status = 'PAID'",
        (member_id,),
    )
    already_paid = {first_day_of_month(r["for_month"]) for r in paid_rows}
    to_record = [m for m in months_list if m not in already_paid]
    if not to_record:
        return None, [_("All months in the selected range are already marked PAID for %(name)s.", name=member["full_name"])]

    unit_amount = get_decimal_setting("monthly_contribution")
    total_amount = unit_amount * len(to_record)

    with transaction():
        tx_code = _next_tx_code_locked(payment_date.year)
        tx_res = execute(
            """
            INSERT INTO payment_transactions
                (tx_code, payer_member_id, payer_name, total_amount, payment_date,
                 payment_method, reference_id, is_historical, historical_source,
                 notes, status, recorded_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, TRUE, %s, %s, 'COMPLETED', %s)
            """,
            (
                tx_code,
                member_id,
                member["full_name"],
                total_amount,
                payment_date,
                method,
                ref_id,
                historical_source[:150],
                f"Historical Oct 2022+ range ({start_month.strftime('%b %Y')} - {end_month.strftime('%b %Y')})",
                recorded_by_user_id,
            ),
        )
        transaction_id = tx_res["lastrowid"]

        for fm in to_record:
            c_res = execute(
                """
                INSERT INTO contributions
                    (member_id, for_month, amount, payment_date, payment_method, reference_id,
                     payment_transaction_id, is_historical, historical_source, remarks, status, recorded_by)
                VALUES (%s, %s, %s, %s, %s, %s, %s, TRUE, %s, %s, 'PAID', %s)
                """,
                (
                    member_id,
                    fm,
                    unit_amount,
                    payment_date,
                    method,
                    ref_id,
                    transaction_id,
                    historical_source[:150],
                    f"Historical collection ({tx_code})",
                    recorded_by_user_id,
                ),
            )
            execute(
                """
                INSERT INTO contribution_allocations
                    (transaction_id, contribution_id, member_id, allocated_amount, fine_amount)
                VALUES (%s, %s, %s, %s, 0.00)
                """,
                (transaction_id, c_res["lastrowid"], member_id, unit_amount),
            )

    return {
        "transaction_id": transaction_id,
        "tx_code": tx_code,
        "member_code": member["member_code"],
        "full_name": member["full_name"],
        "months_recorded": len(to_record),
        "skipped_months": len(months_list) - len(to_record),
        "total_amount": total_amount,
    }, []
