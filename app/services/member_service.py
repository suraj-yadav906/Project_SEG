"""Member registration, search, editing, status changes, and CSV import."""

import csv
from datetime import date, datetime
import io
import math
import re
from flask_babel import gettext as _
from werkzeug.security import generate_password_hash

from app.db import execute, query_all, query_one, transaction
from app.services.audit_service import log_audit
from app.services.auth_service import generate_temp_password

SORT_MAP = {
    "code_asc": "m.member_code ASC",
    "code_desc": "m.member_code DESC",
    "name_asc": "m.full_name ASC",
    "name_desc": "m.full_name DESC",
    "reg_desc": "m.registration_date DESC, m.member_code DESC",
    "reg_asc": "m.registration_date ASC, m.member_code ASC",
}


def _normalize_phone(raw_phone):
    """Normalize optional Indian phone number or return (clean_phone, error)."""
    text = (raw_phone or "").strip()
    if not text:
        return None, None
    digits = re.sub(r"[\s\-()]", "", text)
    if digits.startswith("+91"):
        digits = digits[3:]
    elif digits.startswith("91") and len(digits) == 12:
        digits = digits[2:]
    if not re.fullmatch(r"[0-9]{10}", digits):
        return None, _("Phone number must be a valid 10-digit mobile number.")
    return digits, None


def _parse_date(raw_date):
    """Parse YYYY-MM-DD date string within reasonable bounds (2020 to today)."""
    text = (raw_date or "").strip()
    if not text:
        return None, _("Registration date is required.")
    try:
        parsed = datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None, _("Registration date must be in YYYY-MM-DD format.")
    if parsed < date(2020, 1, 1) or parsed > date.today():
        return None, _("Registration date must be between 2020-01-01 and today.")
    return parsed, None


def validate_member_input(data):
    """Validate member fields. Returns (cleaned_dict, errors_list)."""
    errors = []
    full_name = (data.get("full_name") or "").strip()
    fathers_name = (data.get("fathers_name") or "").strip()
    area_or_ward = (data.get("area_or_ward") or "").strip() or None
    address = (data.get("address") or "").strip() or None
    role = (data.get("role") or "MEMBER").strip().upper()

    if len(full_name) < 2 or len(full_name) > 100:
        errors.append(_("Full name must be between 2 and 100 characters."))
    if len(fathers_name) < 2 or len(fathers_name) > 100:
        errors.append(_("Father's name must be between 2 and 100 characters."))
    if area_or_ward and len(area_or_ward) > 50:
        errors.append(_("Ward / area must be 50 characters or less."))
    if address and len(address) > 255:
        errors.append(_("Address must be 255 characters or less."))

    phone, phone_err = _normalize_phone(data.get("phone"))
    if phone_err:
        errors.append(phone_err)

    reg_date, date_err = _parse_date(data.get("registration_date"))
    if date_err:
        errors.append(date_err)

    if role not in ("MEMBER", "ADMIN"):
        errors.append(_("Role must be MEMBER or ADMIN."))

    cleaned = {
        "full_name": full_name,
        "fathers_name": fathers_name,
        "phone": phone,
        "area_or_ward": area_or_ward,
        "address": address,
        "registration_date": reg_date,
        "role": role,
    }
    return cleaned, errors


def _next_member_code_locked():
    """Compute next SEG-XXXX code inside an active transaction."""
    row = query_one(
        """
        SELECT member_code
        FROM members
        WHERE member_code REGEXP '^SEG-[0-9]+$'
        ORDER BY CAST(SUBSTRING(member_code, 5) AS UNSIGNED) DESC
        LIMIT 1
        FOR UPDATE
        """
    )
    if not row:
        return "SEG-0001"
    last_num = int(row["member_code"].split("-", 1)[1])
    return f"SEG-{last_num + 1:04d}"


def preview_next_member_code():
    """Read-only preview of the next member code for display on forms."""
    row = query_one(
        """
        SELECT member_code
        FROM members
        WHERE member_code REGEXP '^SEG-[0-9]+$'
        ORDER BY CAST(SUBSTRING(member_code, 5) AS UNSIGNED) DESC
        LIMIT 1
        """
    )
    if not row:
        return "SEG-0001"
    last_num = int(row["member_code"].split("-", 1)[1])
    return f"SEG-{last_num + 1:04d}"


def create_member(data, admin_user_id):
    """Create a member + linked login user with temporary password inside one transaction."""
    cleaned, errors = validate_member_input(data)
    if errors:
        return None, errors

    temp_pw = generate_temp_password()
    pw_hash = generate_password_hash(temp_pw)

    with transaction():
        member_code = _next_member_code_locked()
        res = execute(
            """
            INSERT INTO members
                (member_code, full_name, fathers_name, phone, area_or_ward, address, registration_date, status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'ACTIVE')
            """,
            (
                member_code,
                cleaned["full_name"],
                cleaned["fathers_name"],
                cleaned["phone"],
                cleaned["area_or_ward"],
                cleaned["address"],
                cleaned["registration_date"],
            ),
        )
        member_id = res["lastrowid"]

        execute(
            """
            INSERT INTO users (member_id, password_hash, role, is_active, must_change_password)
            VALUES (%s, %s, %s, TRUE, TRUE)
            """,
            (member_id, pw_hash, cleaned["role"]),
        )

        log_audit(
            user_id=admin_user_id,
            action="CREATE",
            table_name="members",
            record_id=member_id,
            new_value={
                "member_code": member_code,
                "full_name": cleaned["full_name"],
                "area_or_ward": cleaned["area_or_ward"],
                "registration_date": str(cleaned["registration_date"]),
                "role": cleaned["role"],
            },
        )

    return {
        "member_id": member_id,
        "member_code": member_code,
        "full_name": cleaned["full_name"],
        "temp_password": temp_pw,
    }, []


def get_member_by_id(member_id):
    """Fetch a single member record joined with user role."""
    return query_one(
        """
        SELECT
            m.*,
            u.user_id,
            u.role,
            u.is_active AS user_is_active
        FROM members m
        LEFT JOIN users u ON u.member_id = m.member_id
        WHERE m.member_id = %s
        """,
        (member_id,),
    )


def update_member(member_id, data, admin_user_id):
    """Update editable member fields and record before/after values in audit_log."""
    existing = get_member_by_id(member_id)
    if not existing:
        return [_("Member not found.")]

    cleaned, errors = validate_member_input(data)
    if errors:
        return errors

    old_snapshot = {
        "full_name": existing["full_name"],
        "fathers_name": existing["fathers_name"],
        "phone": existing["phone"],
        "area_or_ward": existing["area_or_ward"],
        "registration_date": str(existing["registration_date"]),
    }
    new_snapshot = {
        "full_name": cleaned["full_name"],
        "fathers_name": cleaned["fathers_name"],
        "phone": cleaned["phone"],
        "area_or_ward": cleaned["area_or_ward"],
        "registration_date": str(cleaned["registration_date"]),
    }

    with transaction():
        execute(
            """
            UPDATE members
            SET full_name = %s,
                fathers_name = %s,
                phone = %s,
                area_or_ward = %s,
                address = %s,
                registration_date = %s,
                is_pre_generated = FALSE
            WHERE member_id = %s
            """,
            (
                cleaned["full_name"],
                cleaned["fathers_name"],
                cleaned["phone"],
                cleaned["area_or_ward"],
                cleaned["address"],
                cleaned["registration_date"],
                member_id,
            ),
        )
        log_audit(
            user_id=admin_user_id,
            action="UPDATE",
            table_name="members",
            record_id=member_id,
            old_value=old_snapshot,
            new_value=new_snapshot,
        )
    return []


def toggle_member_status(member_id, admin_user_id):
    """Mark a member INACTIVE or ACTIVE (never delete), protecting the last Admin."""
    member = get_member_by_id(member_id)
    if not member:
        return None, _("Member not found.")

    old_status = member["status"]
    new_status = "INACTIVE" if old_status == "ACTIVE" else "ACTIVE"

    if new_status == "INACTIVE" and member.get("role") == "ADMIN":
        other_admins = query_one(
            """
            SELECT COUNT(*) AS cnt
            FROM users u
            JOIN members m ON m.member_id = u.member_id
            WHERE u.role = 'ADMIN'
              AND u.is_active = TRUE
              AND m.status = 'ACTIVE'
              AND m.member_id <> %s
            """,
            (member_id,),
        )
        if not other_admins or int(other_admins["cnt"]) == 0:
            return None, _("Cannot mark the last active Admin as INACTIVE.")

    with transaction():
        execute(
            "UPDATE members SET status = %s WHERE member_id = %s",
            (new_status, member_id),
        )
        log_audit(
            user_id=admin_user_id,
            action="TOGGLE_STATUS",
            table_name="members",
            record_id=member_id,
            old_value={"status": old_status},
            new_value={"status": new_status},
        )
    return new_status, None


def list_members_paginated(q="", status="", ward="", sort="code_asc", page=1, per_page=15):
    """Search, filter, sort, and paginate members using parameterized SQL only."""
    where_clauses = ["1=1"]
    params = []

    q_clean = (q or "").strip()
    if q_clean:
        like_term = f"%{q_clean}%"
        where_clauses.append(
            "(m.member_code LIKE %s OR m.full_name LIKE %s OR m.fathers_name LIKE %s OR m.phone LIKE %s OR m.area_or_ward LIKE %s)"
        )
        params.extend([like_term, like_term, like_term, like_term, like_term])

    status_clean = (status or "").strip().upper()
    if status_clean in ("ACTIVE", "INACTIVE"):
        where_clauses.append("m.status = %s")
        params.append(status_clean)

    ward_clean = (ward or "").strip()
    if ward_clean:
        where_clauses.append("m.area_or_ward = %s")
        params.append(ward_clean)

    where_sql = " AND ".join(where_clauses)
    order_sql = SORT_MAP.get(sort, SORT_MAP["code_asc"])

    count_row = query_one(
        f"SELECT COUNT(*) AS total FROM members m WHERE {where_sql}",
        tuple(params),
    )
    total = int(count_row["total"]) if count_row else 0
    total_pages = max(1, math.ceil(total / per_page))
    page = max(1, min(page, total_pages))
    offset = (page - 1) * per_page

    rows = query_all(
        f"""
        SELECT
            m.*,
            u.role
        FROM members m
        LEFT JOIN users u ON u.member_id = m.member_id
        WHERE {where_sql}
        ORDER BY {order_sql}
        LIMIT %s OFFSET %s
        """,
        tuple(params + [per_page, offset]),
    )

    ward_rows = query_all(
        """
        SELECT DISTINCT area_or_ward
        FROM members
        WHERE area_or_ward IS NOT NULL AND TRIM(area_or_ward) <> ''
        ORDER BY area_or_ward ASC
        """
    )
    wards = [r["area_or_ward"] for r in ward_rows]

    return {
        "rows": rows,
        "total": total,
        "page": page,
        "per_page": per_page,
        "total_pages": total_pages,
        "wards": wards,
    }


def list_active_members_brief():
    """Return lightweight list of active members for dropdown selectors."""
    return query_all(
        """
        SELECT member_id, member_code, full_name, area_or_ward, registration_date
        FROM members
        WHERE status = 'ACTIVE'
        ORDER BY member_code ASC
        """
    )


def import_members_from_csv(file_bytes, admin_user_id):
    """
    Validate and import members from UTF-8 CSV bytes atomically.
    Required columns: full_name, fathers_name, registration_date
    Optional columns: phone, area_or_ward, role
    Returns (created_credentials_list, errors_list).
    """
    try:
        text = file_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        return [], [_("CSV file must be saved in UTF-8 encoding (so Hindi and English text read cleanly).")]

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return [], [_("CSV file is empty or missing a header row.")]

    normalized_headers = {h.strip().lower(): h for h in reader.fieldnames if h}
    required_cols = {"full_name", "fathers_name", "registration_date"}
    missing = required_cols - set(normalized_headers.keys())
    if missing:
        return [], [
            _("Missing required CSV columns: %(cols)s", cols=", ".join(sorted(missing)))
        ]

    validated_rows = []
    errors = []

    for row_idx, raw_row in enumerate(reader, start=2):
        if row_idx > 501:
            errors.append(_("CSV import is limited to 500 rows per upload."))
            break

        row_dict = {
            "full_name": raw_row.get(normalized_headers["full_name"], ""),
            "fathers_name": raw_row.get(normalized_headers["fathers_name"], ""),
            "registration_date": raw_row.get(normalized_headers["registration_date"], ""),
            "phone": raw_row.get(normalized_headers.get("phone", ""), ""),
            "area_or_ward": raw_row.get(normalized_headers.get("area_or_ward", ""), ""),
            "role": raw_row.get(normalized_headers.get("role", ""), "") or "MEMBER",
        }
        # Skip completely blank trailing lines
        if not any(str(v).strip() for v in row_dict.values() if v):
            continue

        cleaned, row_errors = validate_member_input(row_dict)
        if row_errors:
            for err in row_errors:
                errors.append(_("Row %(num)s: %(msg)s", num=row_idx, msg=err))
        else:
            validated_rows.append(cleaned)

    if errors:
        return [], errors
    if not validated_rows:
        return [], [_("No valid member rows were found in the CSV file.")]

    created = []
    with transaction():
        for item in validated_rows:
            member_code = _next_member_code_locked()
            temp_pw = generate_temp_password()
            pw_hash = generate_password_hash(temp_pw)

            res = execute(
                """
                INSERT INTO members
                    (member_code, full_name, fathers_name, phone, area_or_ward, registration_date, status)
                VALUES (%s, %s, %s, %s, %s, %s, 'ACTIVE')
                """,
                (
                    member_code,
                    item["full_name"],
                    item["fathers_name"],
                    item["phone"],
                    item["area_or_ward"],
                    item["registration_date"],
                ),
            )
            member_id = res["lastrowid"]
            execute(
                """
                INSERT INTO users (member_id, password_hash, role, is_active, must_change_password)
                VALUES (%s, %s, %s, TRUE, TRUE)
                """,
                (member_id, pw_hash, item["role"]),
            )
            log_audit(
                user_id=admin_user_id,
                action="CSV_IMPORT",
                table_name="members",
                record_id=member_id,
                new_value={"member_code": member_code, "full_name": item["full_name"]},
            )
            created.append(
                {
                    "member_code": member_code,
                    "full_name": item["full_name"],
                    "role": item["role"],
                    "temp_password": temp_pw,
                }
            )

    return created, []


def get_pending_registrations_count():
    """Count public member self-registration requests awaiting Admin approval."""
    try:
        row = query_one("SELECT COUNT(*) AS cnt FROM member_registrations WHERE status = 'PENDING'")
        return int(row["cnt"]) if row else 0
    except Exception:
        return 0


def submit_member_registration(data):
    """Validate and submit a public self-registration request for Admin approval."""
    errors = []
    full_name = (data.get("full_name") or "").strip()
    fathers_name = (data.get("fathers_name") or "").strip()
    area_or_ward = (data.get("area_or_ward") or "").strip() or None
    address = (data.get("address") or "").strip() or None
    notes = (data.get("notes") or "").strip() or None

    if len(full_name) < 2 or len(full_name) > 100:
        errors.append(_("Full name must be between 2 and 100 characters."))
    if len(fathers_name) < 2 or len(fathers_name) > 100:
        errors.append(_("Father's name must be between 2 and 100 characters."))

    phone, phone_err = _normalize_phone(data.get("phone"))
    if phone_err:
        errors.append(phone_err)
    elif not phone:
        errors.append(_("Mobile number is required for self-registration."))

    if area_or_ward and len(area_or_ward) > 50:
        errors.append(_("Ward / area must be 50 characters or less."))
    if address and len(address) > 255:
        errors.append(_("Address must be 255 characters or less."))
    if notes and len(notes) > 255:
        errors.append(_("Notes must be 255 characters or less."))

    raw_date = (data.get("requested_date") or date.today().isoformat()).strip()
    reg_date, date_err = _parse_date(raw_date)
    if date_err:
        errors.append(date_err)

    if errors:
        return None, errors

    dup_pending = query_one(
        "SELECT registration_id FROM member_registrations WHERE phone = %s AND status = 'PENDING'",
        (phone,),
    )
    if dup_pending:
        return None, [_("A registration request with this mobile number is already pending review.")]

    with transaction():
        res = execute(
            """
            INSERT INTO member_registrations
                (full_name, fathers_name, phone, area_or_ward, address, requested_date, notes, status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'PENDING')
            """,
            (full_name, fathers_name, phone, area_or_ward, address, reg_date, notes),
        )
    return {"registration_id": res["lastrowid"], "full_name": full_name}, []


def list_registration_requests(status="PENDING"):
    """List self-registration requests for Admin review."""
    where_sql = "WHERE 1=1"
    params = []
    st = (status or "").strip().upper()
    if st in ("PENDING", "APPROVED", "REJECTED"):
        where_sql += " AND r.status = %s"
        params.append(st)
    return query_all(
        f"""
        SELECT r.*, m.member_code, rm.full_name AS reviewed_by_name
        FROM member_registrations r
        LEFT JOIN members m ON m.member_id = r.member_id
        LEFT JOIN users ru ON ru.user_id = r.reviewed_by
        LEFT JOIN members rm ON rm.member_id = ru.member_id
        {where_sql}
        ORDER BY FIELD(r.status, 'PENDING', 'APPROVED', 'REJECTED'), r.created_at DESC
        LIMIT 200
        """,
        tuple(params),
    )


def approve_member_registration(registration_id, admin_user_id):
    """Approve a PENDING self-registration, creating Member ID + temporary password."""
    with transaction():
        reg = query_one(
            "SELECT * FROM member_registrations WHERE registration_id = %s FOR UPDATE",
            (registration_id,),
        )
        if not reg:
            return None, _("Registration request not found.")
        if reg["status"] != "PENDING":
            return None, _("Only PENDING registration requests can be approved.")

        member_code = _next_member_code_locked()
        temp_pw = generate_temp_password()
        pw_hash = generate_password_hash(temp_pw)

        m_res = execute(
            """
            INSERT INTO members
                (member_code, full_name, fathers_name, phone, area_or_ward, address, registration_date, status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'ACTIVE')
            """,
            (
                member_code,
                reg["full_name"],
                reg["fathers_name"],
                reg["phone"],
                reg["area_or_ward"],
                reg["address"],
                reg["requested_date"],
            ),
        )
        member_id = m_res["lastrowid"]

        execute(
            """
            INSERT INTO users (member_id, password_hash, role, is_active, must_change_password, profile_verified)
            VALUES (%s, %s, 'MEMBER', TRUE, TRUE, FALSE)
            """,
            (member_id, pw_hash),
        )
        execute(
            """
            UPDATE member_registrations
            SET status = 'APPROVED', member_id = %s, reviewed_by = %s, reviewed_at = NOW()
            WHERE registration_id = %s
            """,
            (member_id, admin_user_id, registration_id),
        )
        log_audit(
            user_id=admin_user_id,
            action="APPROVE_REGISTRATION",
            table_name="member_registrations",
            record_id=registration_id,
            new_value={"member_id": member_id, "member_code": member_code},
        )

    return {
        "member_id": member_id,
        "member_code": member_code,
        "full_name": reg["full_name"],
        "phone": reg["phone"],
        "temp_password": temp_pw,
    }, None


def reject_member_registration(registration_id, reason, admin_user_id):
    """Reject a PENDING registration request with a written note."""
    clean_reason = (reason or "").strip()
    if len(clean_reason) < 5:
        return _("Please enter a clear reason (at least 5 characters) for rejecting this registration.")
    with transaction():
        reg = query_one(
            "SELECT registration_id, status FROM member_registrations WHERE registration_id = %s FOR UPDATE",
            (registration_id,),
        )
        if not reg:
            return _("Registration request not found.")
        if reg["status"] != "PENDING":
            return _("Only PENDING registration requests can be rejected.")
        execute(
            """
            UPDATE member_registrations
            SET status = 'REJECTED', review_note = %s, reviewed_by = %s, reviewed_at = NOW()
            WHERE registration_id = %s
            """,
            (clean_reason[:255], admin_user_id, registration_id),
        )
        log_audit(
            user_id=admin_user_id,
            action="REJECT_REGISTRATION",
            table_name="member_registrations",
            record_id=registration_id,
            new_value={"status": "REJECTED", "reason": clean_reason[:255]},
        )
    return None


def bulk_generate_member_accounts(count, admin_user_id, default_ward="", assigned_note=""):
    """Pre-generate N (e.g. 50 or 60) unique Member IDs + temporary passwords for initial onboarding."""
    try:
        n = int(count)
    except (TypeError, ValueError):
        return [], [_("Please enter a valid number of accounts to generate.")]
    if n < 1 or n > 250:
        return [], [_("Please generate between 1 and 250 accounts in a single batch.")]

    ward = (default_ward or "").strip()[:50] or None
    note = (assigned_note or "").strip()[:150] or "Initial Member Batch"
    today = date.today()
    generated = []

    from concurrent.futures import ThreadPoolExecutor

    def _make_cred(_i):
        pw = generate_temp_password()
        return pw, generate_password_hash(pw)

    with ThreadPoolExecutor(max_workers=min(8, n)) as pool:
        cred_pairs = list(pool.map(_make_cred, range(n)))

    with transaction():
        for temp_pw, pw_hash in cred_pairs:
            member_code = _next_member_code_locked()
            placeholder_name = f"Member {member_code}"

            m_res = execute(
                """
                INSERT INTO members
                    (member_code, full_name, fathers_name, phone, area_or_ward,
                     registration_date, status, is_pre_generated, assigned_note)
                VALUES (%s, %s, %s, NULL, %s, %s, 'ACTIVE', TRUE, %s)
                """,
                (member_code, placeholder_name, "To Be Updated", ward, today, note),
            )
            member_id = m_res["lastrowid"]
            execute(
                """
                INSERT INTO users
                    (member_id, password_hash, role, is_active, must_change_password, profile_verified)
                VALUES (%s, %s, 'MEMBER', TRUE, TRUE, FALSE)
                """,
                (member_id, pw_hash),
            )
            generated.append(
                {
                    "member_id": member_id,
                    "member_code": member_code,
                    "temp_password": temp_pw,
                    "role": "MEMBER",
                    "ward": ward or "",
                }
            )

        log_audit(
            user_id=admin_user_id,
            action="BULK_GENERATE_ACCOUNTS",
            table_name="members",
            record_id=None,
            new_value={
                "count": n,
                "first_code": generated[0]["member_code"],
                "last_code": generated[-1]["member_code"],
            },
        )

    return generated, []


def verify_and_update_own_profile(member_id, user_id, data):
    """Allow a logged-in member to verify and complete their own profile on first login or anytime."""
    existing = get_member_by_id(member_id)
    if not existing:
        return [_("Member profile not found.")]

    errors = []
    full_name = (data.get("full_name") or "").strip()
    fathers_name = (data.get("fathers_name") or "").strip()
    area_or_ward = (data.get("area_or_ward") or "").strip() or None
    address = (data.get("address") or "").strip() or None

    if len(full_name) < 2 or len(full_name) > 100 or full_name.startswith("Member SEG-"):
        errors.append(_("Please enter your real full name (2 to 100 characters)."))
    if len(fathers_name) < 2 or len(fathers_name) > 100 or fathers_name.lower() == "to be updated":
        errors.append(_("Please enter your father's full name."))
    if area_or_ward and len(area_or_ward) > 50:
        errors.append(_("Ward / area must be 50 characters or less."))
    if address and len(address) > 255:
        errors.append(_("Address must be 255 characters or less."))

    phone, phone_err = _normalize_phone(data.get("phone"))
    if phone_err:
        errors.append(phone_err)
    elif not phone:
        errors.append(_("Please enter your 10-digit mobile number."))

    if errors:
        return errors

    with transaction():
        execute(
            """
            UPDATE members
            SET full_name = %s,
                fathers_name = %s,
                phone = %s,
                area_or_ward = %s,
                address = %s,
                is_pre_generated = FALSE
            WHERE member_id = %s
            """,
            (full_name, fathers_name, phone, area_or_ward, address, member_id),
        )
        execute(
            "UPDATE users SET profile_verified = TRUE WHERE user_id = %s",
            (user_id,),
        )
        log_audit(
            user_id=user_id,
            action="VERIFY_PROFILE",
            table_name="members",
            record_id=member_id,
            old_value={"full_name": existing["full_name"], "phone": existing["phone"]},
            new_value={"full_name": full_name, "phone": phone},
        )
    return []
