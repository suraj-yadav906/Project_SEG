"""Expense recording, auto serials, categories, safe receipt uploads, and reversals."""

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import os
from flask_babel import gettext as _

from app.db import execute, query_all, query_one, transaction
from app.services.audit_service import log_audit
from app.services.finance_service import parse_year_month
from app.services.settings_service import get_decimal_setting
from app.services.upload_service import validate_and_save_upload


def list_categories(active_only=True):
    """Return expense categories ordered by name."""
    if active_only:
        return query_all(
            "SELECT category_id, name, is_active FROM expense_categories WHERE is_active = TRUE ORDER BY name ASC"
        )
    return query_all(
        "SELECT category_id, name, is_active FROM expense_categories ORDER BY name ASC"
    )


def create_category(name, admin_user_id):
    """Add a new expense category and audit it."""
    clean_name = (name or "").strip()
    if len(clean_name) < 2 or len(clean_name) > 80:
        return _("Category name must be between 2 and 80 characters.")

    existing = query_one(
        "SELECT category_id FROM expense_categories WHERE LOWER(name) = LOWER(%s)",
        (clean_name,),
    )
    if existing:
        return _("A category with that name already exists.")

    with transaction():
        res = execute(
            "INSERT INTO expense_categories (name, is_active) VALUES (%s, TRUE)",
            (clean_name,),
        )
        log_audit(
            user_id=admin_user_id,
            action="CREATE",
            table_name="expense_categories",
            record_id=res["lastrowid"],
            new_value={"name": clean_name},
        )
    return None


def toggle_category_status(category_id, admin_user_id):
    """Activate or deactivate an expense category without deleting it."""
    cat = query_one(
        "SELECT category_id, name, is_active FROM expense_categories WHERE category_id = %s",
        (category_id,),
    )
    if not cat:
        return _("Category not found.")

    old_active = bool(cat["is_active"])
    new_active = not old_active
    with transaction():
        execute(
            "UPDATE expense_categories SET is_active = %s WHERE category_id = %s",
            (new_active, category_id),
        )
        log_audit(
            user_id=admin_user_id,
            action="TOGGLE_ACTIVE",
            table_name="expense_categories",
            record_id=category_id,
            old_value={"is_active": old_active},
            new_value={"is_active": new_active},
        )
    return None


def list_admin_approvers():
    """Return active Admin users who can approve expenses."""
    return query_all(
        """
        SELECT u.user_id, m.member_code, m.full_name
        FROM users u
        JOIN members m ON m.member_id = u.member_id
        WHERE u.role = 'ADMIN'
          AND u.is_active = TRUE
          AND m.status = 'ACTIVE'
        ORDER BY m.member_code ASC
        """
    )


def _next_expense_serial_locked(year):
    """Compute next EXP-YYYY-NNNN serial number inside an active transaction."""
    prefix = f"EXP-{year}-"
    row = query_one(
        """
        SELECT serial_no
        FROM expenses
        WHERE serial_no LIKE %s
        ORDER BY CAST(SUBSTRING_INDEX(serial_no, '-', -1) AS UNSIGNED) DESC
        LIMIT 1
        FOR UPDATE
        """,
        (f"{prefix}%",),
    )
    if not row:
        return f"{prefix}0001"
    last_num = int(row["serial_no"].split("-")[-1])
    return f"{prefix}{last_num + 1:04d}"


def preview_next_expense_serial(year=None):
    """Read-only preview of the next expense serial number."""
    yr = year or date.today().year
    prefix = f"EXP-{yr}-"
    row = query_one(
        """
        SELECT serial_no
        FROM expenses
        WHERE serial_no LIKE %s
        ORDER BY CAST(SUBSTRING_INDEX(serial_no, '-', -1) AS UNSIGNED) DESC
        LIMIT 1
        """,
        (f"{prefix}%",),
    )
    if not row:
        return f"{prefix}0001"
    last_num = int(row["serial_no"].split("-")[-1])
    return f"{prefix}{last_num + 1:04d}"


def _validate_and_save_receipt(file_storage, year, upload_folder, allowed_exts):
    """Validate receipt extension + magic bytes via shared upload helper."""
    return validate_and_save_upload(
        file_storage,
        upload_folder=upload_folder,
        prefix=f"exp_{year}",
        allowed_exts=allowed_exts,
        optional=True,
    )


def record_expense(data, file_storage, recorded_by_user_id, upload_folder, allowed_exts):
    """
    Validate and record an expense atomically.
    Triggers a self-approval warning if amount >= large_expense_threshold and
    approved_by == recorded_by_user_id without explicit acknowledgement.
    Returns (result_dict, errors_list, needs_self_approval_warning_bool).
    """
    errors = []
    description = (data.get("description") or "").strip()
    notes = (data.get("notes") or "").strip() or None
    receipt_ref = (data.get("receipt_ref") or "").strip() or None
    beneficiary_name = (data.get("beneficiary_name") or "").strip() or None
    beneficiary_category = (data.get("beneficiary_category") or "").strip() or None
    is_historical = str(data.get("is_historical") or "").lower() in ("1", "true", "on", "yes")
    historical_source = (data.get("historical_source") or "").strip() or None
    ack_self = str(data.get("acknowledge_self_approval") or "").lower() in ("1", "true", "on", "yes")

    if len(description) < 3 or len(description) > 255:
        errors.append(_("Description must be between 3 and 255 characters."))
    if receipt_ref and len(receipt_ref) > 100:
        errors.append(_("Receipt reference must be 100 characters or less."))
    if beneficiary_name and len(beneficiary_name) > 120:
        errors.append(_("Beneficiary name must be 120 characters or less."))
    if beneficiary_category and len(beneficiary_category) > 60:
        errors.append(_("Beneficiary category must be 60 characters or less."))
    if is_historical and not historical_source:
        errors.append(_("Please provide the supporting bill/register source for verified historical expenses."))
    if historical_source and len(historical_source) > 150:
        errors.append(_("Historical source must be 150 characters or less."))

    try:
        amount = Decimal(str(data.get("amount") or "").strip())
    except (InvalidOperation, ValueError):
        amount = None
    if amount is None or amount <= 0:
        errors.append(_("Amount must be greater than zero."))
    elif amount > Decimal("10000000"):
        errors.append(_("Amount is unrealistically large."))

    raw_date = (data.get("expense_date") or "").strip()
    try:
        expense_date = datetime.strptime(raw_date, "%Y-%m-%d").date()
    except ValueError:
        expense_date = None
        errors.append(_("Please enter a valid expense date."))
    if expense_date and (expense_date < date(2022, 1, 1) or expense_date > date.today()):
        errors.append(_("Expense date must be between 2022-01-01 and today."))

    try:
        category_id = int(data.get("category_id") or 0)
    except (TypeError, ValueError):
        category_id = 0
    cat_row = query_one(
        "SELECT category_id FROM expense_categories WHERE category_id = %s AND is_active = TRUE",
        (category_id,),
    )
    if not cat_row:
        errors.append(_("Please choose a valid active expense category."))

    try:
        approved_by = int(data.get("approved_by") or 0)
    except (TypeError, ValueError):
        approved_by = 0
    approver_row = query_one(
        """
        SELECT u.user_id
        FROM users u
        JOIN members m ON m.member_id = u.member_id
        WHERE u.user_id = %s AND u.role = 'ADMIN' AND u.is_active = TRUE AND m.status = 'ACTIVE'
        """,
        (approved_by,),
    )
    if not approver_row:
        errors.append(_("Please choose an active Admin as the approver."))

    if errors:
        return None, errors, False

    threshold = get_decimal_setting("large_expense_threshold")
    is_self_large = (approved_by == recorded_by_user_id) and (amount >= threshold)
    if is_self_large and not ack_self:
        return None, [], True

    saved_file, file_err = _validate_and_save_receipt(
        file_storage, expense_date.year, upload_folder, allowed_exts
    )
    if file_err:
        return None, [file_err], False

    try:
        with transaction():
            serial_no = _next_expense_serial_locked(expense_date.year)
            res = execute(
                """
                INSERT INTO expenses
                    (serial_no, description, amount, expense_date, category_id,
                     beneficiary_name, beneficiary_category,
                     recorded_by, approved_by, self_approved_acknowledged,
                     notes, receipt_ref, receipt_file, is_historical, historical_source, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'ACTIVE')
                """,
                (
                    serial_no,
                    description,
                    amount,
                    expense_date,
                    category_id,
                    beneficiary_name,
                    beneficiary_category,
                    recorded_by_user_id,
                    approved_by,
                    bool(is_self_large and ack_self),
                    notes,
                    receipt_ref,
                    saved_file,
                    is_historical,
                    historical_source,
                ),
            )
            expense_id = res["lastrowid"]
    except Exception:
        if saved_file:
            orphan = os.path.join(upload_folder, saved_file)
            if os.path.exists(orphan):
                os.remove(orphan)
        raise

    return {
        "expense_id": expense_id,
        "serial_no": serial_no,
        "amount": amount,
    }, [], False


def reverse_expense(expense_id, reason, admin_user_id):
    """Reverse an ACTIVE expense atomically with a written reason."""
    reason_clean = (reason or "").strip()
    if len(reason_clean) < 5:
        return _("Please provide a clear written reason (at least 5 characters) for reversing this expense.")

    row = query_one(
        "SELECT expense_id, status FROM expenses WHERE expense_id = %s",
        (expense_id,),
    )
    if not row:
        return _("Expense record not found.")
    if row["status"] == "REVERSED":
        return _("This expense has already been reversed.")

    with transaction():
        execute(
            """
            INSERT INTO reversals (expense_id, reason, reversed_by)
            VALUES (%s, %s, %s)
            """,
            (expense_id, reason_clean, admin_user_id),
        )
        execute(
            "UPDATE expenses SET status = 'REVERSED' WHERE expense_id = %s",
            (expense_id,),
        )
    return None


def list_expenses_filtered(category_id=None, status="", q="", month_str="", year=None, historical="", limit=150):
    """List expenses with category, beneficiary, historical, recorder, approver, and reversal details."""
    where_parts = ["1=1"]
    params = []

    if category_id:
        where_parts.append("e.category_id = %s")
        params.append(category_id)

    status_clean = (status or "").strip().upper()
    if status_clean in ("ACTIVE", "REVERSED"):
        where_parts.append("e.status = %s")
        params.append(status_clean)

    parsed_month = parse_year_month(month_str) if month_str else None
    if parsed_month:
        where_parts.append("DATE_FORMAT(e.expense_date, '%%Y-%%m-01') = %s")
        params.append(parsed_month.strftime("%Y-%m-%d"))

    if year:
        where_parts.append("YEAR(e.expense_date) = %s")
        params.append(int(year))

    if historical == "1":
        where_parts.append("e.is_historical = TRUE")
    elif historical == "0":
        where_parts.append("e.is_historical = FALSE")

    q_clean = (q or "").strip()
    if q_clean:
        like_val = f"%{q_clean}%"
        where_parts.append(
            "(e.serial_no LIKE %s OR e.description LIKE %s OR COALESCE(e.beneficiary_name, '') LIKE %s OR COALESCE(e.receipt_ref, '') LIKE %s)"
        )
        params.extend([like_val, like_val, like_val, like_val])

    params.append(limit)
    return query_all(
        f"""
        SELECT
            e.*,
            ec.name AS category_name,
            rm.full_name AS recorded_by_name,
            rm.member_code AS recorded_by_code,
            am.full_name AS approved_by_name,
            am.member_code AS approved_by_code,
            rev.reason AS reversal_reason,
            rev.reversed_at
        FROM expenses e
        JOIN expense_categories ec ON ec.category_id = e.category_id
        JOIN users ru ON ru.user_id = e.recorded_by
        JOIN members rm ON rm.member_id = ru.member_id
        LEFT JOIN users au ON au.user_id = e.approved_by
        LEFT JOIN members am ON am.member_id = au.member_id
        LEFT JOIN reversals rev ON rev.expense_id = e.expense_id
        WHERE {' AND '.join(where_parts)}
        ORDER BY e.expense_date DESC, e.expense_id DESC
        LIMIT %s
        """,
        tuple(params),
    )


def get_expense_by_id(expense_id):
    """Fetch one expense record."""
    return query_one(
        """
        SELECT e.*, ec.name AS category_name
        FROM expenses e
        JOIN expense_categories ec ON ec.category_id = e.category_id
        WHERE e.expense_id = %s
        """,
        (expense_id,),
    )
