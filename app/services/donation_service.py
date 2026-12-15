"""External donor donations and general income management (separate from member dues)."""

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import re
import pymysql
from flask_babel import gettext as _

from app.db import execute, query_all, query_one, transaction
from app.services.audit_service import log_audit
from app.services.finance_service import parse_year_month

DONOR_TYPES = [
    ("INDIVIDUAL", "Individual Well-Wisher"),
    ("SOCIAL_WORKER", "Social Worker"),
    ("ORGANIZATION", "Social / Non-Profit Organization"),
    ("POLITICAL_ORG", "Political / Civic Organization"),
    ("WELL_WISHER", "Community Well-Wisher"),
    ("OTHER", "Other External Supporter"),
]

INCOME_CATEGORIES = [
    ("INDIVIDUAL_DONATION", "Individual Member Donation"),
    ("SPECIAL_CONTRIBUTION", "Special Contribution"),
    ("OTHER_INCOME", "Other Source of Income"),
    ("EXTERNAL_DONATION", "External Donation"),
]


def _next_code_locked(table_name, col_name, prefix):
    """Generate sequential DON-YYYY-NNNN or INC-YYYY-NNNN inside a transaction."""
    row = query_one(
        f"""
        SELECT {col_name} AS code_val
        FROM {table_name}
        WHERE {col_name} LIKE %s
        ORDER BY CAST(SUBSTRING_INDEX({col_name}, '-', -1) AS UNSIGNED) DESC
        LIMIT 1
        FOR UPDATE
        """,
        (f"{prefix}%",),
    )
    if not row:
        return f"{prefix}0001"
    last_num = int(row["code_val"].split("-")[-1])
    return f"{prefix}{last_num + 1:04d}"


def submit_external_donation(data, recorded_by_user_id=None, default_status="VERIFIED"):
    """
    Record an external non-member donation without creating a society member account.
    Public submissions use default_status='PENDING' for Admin verification.
    Admin entries use default_status='VERIFIED'.
    Returns (result_dict, errors_list).
    """
    errors = []
    donor_name = (data.get("donor_name") or "").strip()
    donor_type = (data.get("donor_type") or "INDIVIDUAL").strip().upper()
    organization_name = (data.get("organization_name") or "").strip() or None
    phone = (data.get("phone") or "").strip() or None
    email = (data.get("email") or "").strip() or None
    address = (data.get("address") or "").strip() or None
    purpose = (data.get("purpose") or "").strip()
    method = (data.get("payment_method") or "UPI").strip().upper()
    ref_id = (data.get("reference_id") or "").strip() or None
    remarks = (data.get("remarks") or "").strip() or None
    is_historical = str(data.get("is_historical") or "").lower() in ("1", "true", "on", "yes")
    historical_source = (data.get("historical_source") or "").strip() or None

    if len(donor_name) < 2 or len(donor_name) > 120:
        errors.append(_("Donor name must be between 2 and 120 characters."))
    valid_types = {k for k, _lbl in DONOR_TYPES}
    if donor_type not in valid_types:
        errors.append(_("Please select a valid donor category."))
    if phone and not re.fullmatch(r"[0-9+\-\s()]{7,20}", phone):
        errors.append(_("Please enter a valid contact phone number."))
    if email and (len(email) > 120 or "@" not in email):
        errors.append(_("Please enter a valid email address."))
    if len(purpose) < 3 or len(purpose) > 150:
        errors.append(_("Donation purpose must be between 3 and 150 characters."))

    try:
        amount = Decimal(str(data.get("amount") or "").strip())
    except (InvalidOperation, ValueError):
        amount = None
    if amount is None or amount <= 0:
        errors.append(_("Donation amount must be greater than zero."))
    elif amount > Decimal("100000000"):
        errors.append(_("Donation amount is unrealistically large."))

    raw_date = (data.get("donation_date") or "").strip()
    try:
        donation_date = datetime.strptime(raw_date, "%Y-%m-%d").date()
        if donation_date < date(2022, 1, 1) or donation_date > date.today():
            errors.append(_("Donation date must be between 2022-01-01 and today."))
    except ValueError:
        donation_date = None
        errors.append(_("Please enter a valid donation date."))

    if method not in ("CASH", "UPI", "BANK_TRANSFER", "CHEQUE"):
        errors.append(_("Invalid payment method selected."))
    if method == "CASH":
        ref_id = None
    elif method in ("UPI", "BANK_TRANSFER", "CHEQUE") and not ref_id and default_status == "PENDING":
        errors.append(_("Transaction Reference / UTR / Cheque number is required for non-cash donations."))
    if ref_id and len(ref_id) > 60:
        errors.append(_("Reference ID must be 60 characters or less."))

    if is_historical and not historical_source:
        errors.append(_("Please mention the supporting record/receipt source for verified historical entries."))

    if errors:
        return None, errors

    if ref_id:
        dup = query_one(
            "SELECT donation_id FROM external_donations WHERE reference_id = %s AND status IN ('PENDING','VERIFIED')",
            (ref_id,),
        )
        if dup:
            return None, [_("Reference ID '%(ref)s' is already used by another external donation.", ref=ref_id)]

    status_val = "PENDING" if default_status == "PENDING" else "VERIFIED"

    try:
        with transaction():
            d_res = execute(
                """
                INSERT INTO external_donors
                    (donor_name, donor_type, organization_name, phone, email, address)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (donor_name, donor_type, organization_name, phone, email, address),
            )
            donor_id = d_res["lastrowid"]

            receipt_no = _next_code_locked("external_donations", "receipt_no", f"DON-{donation_date.year}-")
            verified_by = recorded_by_user_id if status_val == "VERIFIED" else None

            res = execute(
                """
                INSERT INTO external_donations
                    (receipt_no, donor_id, amount, donation_date, purpose, payment_method,
                     reference_id, is_historical, historical_source, remarks, status,
                     recorded_by, verified_by, verified_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    receipt_no,
                    donor_id,
                    amount,
                    donation_date,
                    purpose,
                    method,
                    ref_id,
                    is_historical,
                    historical_source,
                    remarks,
                    status_val,
                    recorded_by_user_id,
                    verified_by,
                    datetime.now() if status_val == "VERIFIED" else None,
                ),
            )
            donation_id = res["lastrowid"]
            log_audit(
                user_id=recorded_by_user_id,
                action="CREATE" if status_val == "VERIFIED" else "PUBLIC_DONATION_SUBMIT",
                table_name="external_donations",
                record_id=donation_id,
                new_value={
                    "receipt_no": receipt_no,
                    "donor_name": donor_name,
                    "donor_type": donor_type,
                    "amount": str(amount),
                    "status": status_val,
                    "is_historical": is_historical,
                },
            )
    except pymysql.err.IntegrityError:
        return None, [_("Duplicate Reference ID already exists in external donations.")]

    return {
        "donation_id": donation_id,
        "receipt_no": receipt_no,
        "donor_name": donor_name,
        "amount": amount,
        "status": status_val,
    }, []


def verify_external_donation(donation_id, admin_user_id):
    """Verify a PENDING external donation."""
    with transaction():
        row = query_one(
            "SELECT donation_id, receipt_no, status FROM external_donations WHERE donation_id = %s FOR UPDATE",
            (donation_id,),
        )
        if not row:
            return _("External donation not found.")
        if row["status"] != "PENDING":
            return _("Only PENDING external donations can be verified.")
        execute(
            """
            UPDATE external_donations
            SET status = 'VERIFIED', verified_by = %s, verified_at = NOW()
            WHERE donation_id = %s
            """,
            (admin_user_id, donation_id),
        )
        log_audit(
            user_id=admin_user_id,
            action="VERIFY_DONATION",
            table_name="external_donations",
            record_id=donation_id,
            old_value={"status": "PENDING"},
            new_value={"status": "VERIFIED"},
        )
    return None


def reject_external_donation(donation_id, reason, admin_user_id):
    """Reject a PENDING external donation with a written note."""
    clean_reason = (reason or "").strip()
    if len(clean_reason) < 5:
        return _("Please enter a rejection reason (at least 5 characters).")
    with transaction():
        row = query_one(
            "SELECT donation_id, status FROM external_donations WHERE donation_id = %s FOR UPDATE",
            (donation_id,),
        )
        if not row:
            return _("External donation not found.")
        if row["status"] != "PENDING":
            return _("Only PENDING external donations can be rejected.")
        execute(
            """
            UPDATE external_donations
            SET status = 'REJECTED', reversal_reason = %s, verified_by = %s, verified_at = NOW()
            WHERE donation_id = %s
            """,
            (clean_reason, admin_user_id, donation_id),
        )
        log_audit(
            user_id=admin_user_id,
            action="REJECT_DONATION",
            table_name="external_donations",
            record_id=donation_id,
            old_value={"status": "PENDING"},
            new_value={"status": "REJECTED", "reason": clean_reason},
        )
    return None


def reverse_external_donation(donation_id, reason, admin_user_id):
    """Reverse a VERIFIED external donation with a written reason (never delete)."""
    clean_reason = (reason or "").strip()
    if len(clean_reason) < 5:
        return _("Please provide a written reason (at least 5 characters) to reverse this donation.")
    with transaction():
        row = query_one(
            "SELECT donation_id, status FROM external_donations WHERE donation_id = %s FOR UPDATE",
            (donation_id,),
        )
        if not row:
            return _("External donation not found.")
        if row["status"] != "VERIFIED":
            return _("Only VERIFIED donations can be reversed.")
        execute(
            """
            UPDATE external_donations
            SET status = 'REVERSED', reversal_reason = %s, reversed_by = %s, reversed_at = NOW()
            WHERE donation_id = %s
            """,
            (clean_reason, admin_user_id, donation_id),
        )
        log_audit(
            user_id=admin_user_id,
            action="REVERSE",
            table_name="external_donations",
            record_id=donation_id,
            old_value={"status": "VERIFIED"},
            new_value={"status": "REVERSED", "reason": clean_reason},
        )
    return None


def list_external_donations(status="", donor_type="", q="", year=None, month_str="", historical="", limit=250):
    """List external donations with filters."""
    where_parts = ["1=1"]
    params = []

    st = (status or "").strip().upper()
    if st in ("PENDING", "VERIFIED", "REJECTED", "REVERSED"):
        where_parts.append("ed.status = %s")
        params.append(st)

    dt = (donor_type or "").strip().upper()
    if dt in {k for k, _l in DONOR_TYPES}:
        where_parts.append("d.donor_type = %s")
        params.append(dt)

    if year:
        where_parts.append("YEAR(ed.donation_date) = %s")
        params.append(int(year))

    parsed_m = parse_year_month(month_str) if month_str else None
    if parsed_m:
        where_parts.append("DATE_FORMAT(ed.donation_date, '%%Y-%%m-01') = %s")
        params.append(parsed_m.strftime("%Y-%m-%d"))

    if historical == "1":
        where_parts.append("ed.is_historical = TRUE")
    elif historical == "0":
        where_parts.append("ed.is_historical = FALSE")

    q_clean = (q or "").strip()
    if q_clean:
        like_val = f"%{q_clean}%"
        where_parts.append(
            "(ed.receipt_no LIKE %s OR d.donor_name LIKE %s OR COALESCE(d.organization_name, '') LIKE %s OR ed.purpose LIKE %s OR COALESCE(ed.reference_id, '') LIKE %s)"
        )
        params.extend([like_val, like_val, like_val, like_val, like_val])

    params.append(limit)
    return query_all(
        f"""
        SELECT
            ed.*,
            d.donor_name,
            d.donor_type,
            d.organization_name,
            d.phone,
            d.email,
            d.address,
            rm.full_name AS recorded_by_name,
            vm.full_name AS verified_by_name
        FROM external_donations ed
        JOIN external_donors d ON d.donor_id = ed.donor_id
        LEFT JOIN users ru ON ru.user_id = ed.recorded_by
        LEFT JOIN members rm ON rm.member_id = ru.member_id
        LEFT JOIN users vu ON vu.user_id = ed.verified_by
        LEFT JOIN members vm ON vm.member_id = vu.member_id
        WHERE {' AND '.join(where_parts)}
        ORDER BY ed.donation_date DESC, ed.donation_id DESC
        LIMIT %s
        """,
        tuple(params),
    )


def record_income(data, admin_user_id):
    """Record Individual Donation, Special Contribution, or Other Income."""
    errors = []
    category = (data.get("category") or "").strip().upper()
    contributor_name = (data.get("contributor_name") or "").strip()
    raw_member_id = (data.get("member_id") or "").strip()
    method = (data.get("payment_method") or "CASH").strip().upper()
    ref_id = (data.get("reference_id") or "").strip() or None
    remarks = (data.get("remarks") or "").strip() or None
    is_historical = str(data.get("is_historical") or "").lower() in ("1", "true", "on", "yes")
    historical_source = (data.get("historical_source") or "").strip() or None

    valid_cats = {k for k, _l in INCOME_CATEGORIES if k != "EXTERNAL_DONATION"}
    if category not in valid_cats:
        errors.append(_("Please choose a valid income category."))

    member_id = None
    if raw_member_id:
        try:
            member_id = int(raw_member_id)
            m = query_one("SELECT member_id, full_name FROM members WHERE member_id = %s", (member_id,))
            if not m:
                errors.append(_("Selected member was not found."))
            elif not contributor_name:
                contributor_name = m["full_name"]
        except ValueError:
            errors.append(_("Invalid member selection."))

    if len(contributor_name) < 2 or len(contributor_name) > 120:
        errors.append(_("Contributor name must be between 2 and 120 characters."))

    try:
        amount = Decimal(str(data.get("amount") or "").strip())
    except (InvalidOperation, ValueError):
        amount = None
    if amount is None or amount <= 0:
        errors.append(_("Income amount must be greater than zero."))

    raw_date = (data.get("payment_date") or "").strip()
    try:
        payment_date = datetime.strptime(raw_date, "%Y-%m-%d").date()
        if payment_date < date(2022, 1, 1) or payment_date > date.today():
            errors.append(_("Payment date must be between 2022-01-01 and today."))
    except ValueError:
        payment_date = None
        errors.append(_("Please enter a valid payment date."))

    if method not in ("CASH", "UPI", "BANK_TRANSFER", "CHEQUE"):
        errors.append(_("Invalid payment method."))
    if method == "CASH":
        ref_id = None
    if ref_id and len(ref_id) > 60:
        errors.append(_("Reference ID must be 60 characters or less."))

    if is_historical and not historical_source:
        errors.append(_("Please specify the supporting source/register for historical records."))

    if errors:
        return None, errors

    if ref_id:
        dup = query_one(
            "SELECT income_id FROM income_records WHERE reference_id = %s AND status = 'ACTIVE'",
            (ref_id,),
        )
        if dup:
            return None, [_("Reference ID '%(ref)s' is already used by another active income record.", ref=ref_id)]

    try:
        with transaction():
            tx_no = _next_code_locked("income_records", "tx_no", f"INC-{payment_date.year}-")
            res = execute(
                """
                INSERT INTO income_records
                    (tx_no, category, contributor_name, member_id, amount, payment_date,
                     payment_method, reference_id, is_historical, historical_source, remarks,
                     status, recorded_by)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'ACTIVE', %s)
                """,
                (
                    tx_no,
                    category,
                    contributor_name,
                    member_id,
                    amount,
                    payment_date,
                    method,
                    ref_id,
                    is_historical,
                    historical_source,
                    remarks,
                    admin_user_id,
                ),
            )
            income_id = res["lastrowid"]
            log_audit(
                user_id=admin_user_id,
                action="CREATE",
                table_name="income_records",
                record_id=income_id,
                new_value={
                    "tx_no": tx_no,
                    "category": category,
                    "contributor_name": contributor_name,
                    "amount": str(amount),
                    "is_historical": is_historical,
                },
            )
    except pymysql.err.IntegrityError:
        return None, [_("Duplicate Reference ID already exists in income records.")]

    return {"income_id": income_id, "tx_no": tx_no, "amount": amount}, []


def reverse_income_record(income_id, reason, admin_user_id):
    """Reverse an ACTIVE income record with a written reason."""
    clean_reason = (reason or "").strip()
    if len(clean_reason) < 5:
        return _("Please enter a written reason (at least 5 characters) to reverse this income record.")
    with transaction():
        row = query_one(
            "SELECT income_id, status FROM income_records WHERE income_id = %s FOR UPDATE",
            (income_id,),
        )
        if not row:
            return _("Income record not found.")
        if row["status"] != "ACTIVE":
            return _("This income record is already reversed.")
        execute(
            """
            UPDATE income_records
            SET status = 'REVERSED', reversal_reason = %s, reversed_by = %s, reversed_at = NOW()
            WHERE income_id = %s
            """,
            (clean_reason, admin_user_id, income_id),
        )
        log_audit(
            user_id=admin_user_id,
            action="REVERSE",
            table_name="income_records",
            record_id=income_id,
            old_value={"status": "ACTIVE"},
            new_value={"status": "REVERSED", "reason": clean_reason},
        )
    return None


def list_income_records(category="", status="", q="", year=None, month_str="", historical="", limit=250):
    """List income records with filters."""
    where_parts = ["1=1"]
    params = []

    cat = (category or "").strip().upper()
    if cat in {k for k, _l in INCOME_CATEGORIES}:
        where_parts.append("ir.category = %s")
        params.append(cat)

    st = (status or "").strip().upper()
    if st in ("ACTIVE", "REVERSED"):
        where_parts.append("ir.status = %s")
        params.append(st)

    if year:
        where_parts.append("YEAR(ir.payment_date) = %s")
        params.append(int(year))

    parsed_m = parse_year_month(month_str) if month_str else None
    if parsed_m:
        where_parts.append("DATE_FORMAT(ir.payment_date, '%%Y-%%m-01') = %s")
        params.append(parsed_m.strftime("%Y-%m-%d"))

    if historical == "1":
        where_parts.append("ir.is_historical = TRUE")
    elif historical == "0":
        where_parts.append("ir.is_historical = FALSE")

    q_clean = (q or "").strip()
    if q_clean:
        like_val = f"%{q_clean}%"
        where_parts.append(
            "(ir.tx_no LIKE %s OR ir.contributor_name LIKE %s OR COALESCE(ir.reference_id, '') LIKE %s OR COALESCE(ir.remarks, '') LIKE %s)"
        )
        params.extend([like_val, like_val, like_val, like_val])

    params.append(limit)
    return query_all(
        f"""
        SELECT
            ir.*,
            m.member_code,
            rm.full_name AS recorded_by_name
        FROM income_records ir
        LEFT JOIN members m ON m.member_id = ir.member_id
        LEFT JOIN users ru ON ru.user_id = ir.recorded_by
        LEFT JOIN members rm ON rm.member_id = ru.member_id
        WHERE {' AND '.join(where_parts)}
        ORDER BY ir.payment_date DESC, ir.income_id DESC
        LIMIT %s
        """,
        tuple(params),
    )
