"""Public website content services: Leadership team, Activities gallery, About Us CMS, and Contact inquiries."""

from datetime import date, datetime
import re
import threading
import time
from flask import current_app
from flask_babel import gettext as _

from app.db import execute, query_all, query_one, transaction
from app.services.audit_service import log_audit
from app.services.upload_service import validate_and_save_upload

_CONTENT_LOCK = threading.Lock()
_CONTENT_CACHE = {}
_CONTENT_TTL = 60.0


def _content_cache_key(name):
    try:
        cfg = current_app.config
        if cfg.get("TESTING"):
            return None
        return (name, id(current_app._get_current_object()), cfg.get("MYSQL_HOST"), cfg.get("MYSQL_DB"))
    except RuntimeError:
        return None


def invalidate_public_content_cache():
    """Clear cached public leadership, activities, and site_content after admin edits."""
    with _CONTENT_LOCK:
        _CONTENT_CACHE.clear()

DESIGNATIONS = [
    "Founder",
    "President",
    "Vice President",
    "Secretary",
    "Joint Secretary",
    "Treasurer",
    "Committee Member",
]

ASSISTANCE_TYPES = [
    "Helping an Orphan",
    "Girl's Marriage Support",
    "Registered Member Assistance",
    "Non-Member Assistance",
    "Medical / Emergency Assistance",
    "Educational Assistance",
    "Community Welfare Activity",
]

BENEFICIARY_CATEGORIES = [
    "Orphan / Child Support",
    "Girl's Marriage",
    "Registered Member",
    "Non-Member / Community Family",
    "Medical Patient",
    "Student / Education",
    "Village Community",
]


def list_leadership(active_only=True):
    """Return leadership profiles ordered by display_order then leader_id (cached 60s for active)."""
    ck = _content_cache_key("leadership_active") if active_only else None
    now = time.monotonic()
    if ck is not None:
        with _CONTENT_LOCK:
            hit = _CONTENT_CACHE.get(ck)
            if hit and (now - hit[0]) < _CONTENT_TTL:
                return list(hit[1])

    where_sql = "WHERE is_active = TRUE" if active_only else ""
    rows = query_all(
        f"""
        SELECT *
        FROM leadership
        {where_sql}
        ORDER BY display_order ASC, leader_id ASC
        """
    )
    if ck is not None:
        with _CONTENT_LOCK:
            _CONTENT_CACHE[ck] = (now, list(rows))
    return rows


def get_leader(leader_id):
    """Fetch a single leadership profile by ID."""
    return query_one("SELECT * FROM leadership WHERE leader_id = %s", (leader_id,))


def save_leader(data, photo_file, upload_folder, allowed_exts, admin_user_id, leader_id=None):
    """Create or update a leadership profile with optional photo upload."""
    errors = []
    full_name = (data.get("full_name") or "").strip()
    designation = (data.get("designation") or "").strip()
    short_intro = (data.get("short_intro") or "").strip() or None
    responsibilities = (data.get("responsibilities") or "").strip() or None
    contact_info = (data.get("contact_info") or "").strip() or None

    if len(full_name) < 2 or len(full_name) > 100:
        errors.append(_("Name must be between 2 and 100 characters."))
    if len(designation) < 2 or len(designation) > 80:
        errors.append(_("Designation must be between 2 and 80 characters."))
    if short_intro and len(short_intro) > 300:
        errors.append(_("Short introduction must be 300 characters or less."))
    if contact_info and len(contact_info) > 120:
        errors.append(_("Contact info must be 120 characters or less."))

    try:
        display_order = int(data.get("display_order") or 0)
    except (TypeError, ValueError):
        display_order = 0

    existing = get_leader(leader_id) if leader_id else None
    if leader_id and not existing:
        errors.append(_("Leadership profile not found."))

    if errors:
        return None, errors

    saved_photo, file_err = validate_and_save_upload(
        photo_file,
        upload_folder=upload_folder,
        prefix="leader",
        allowed_exts=allowed_exts,
        optional=True,
    )
    if file_err:
        return None, [file_err]

    photo_to_save = saved_photo or (existing["photo_file"] if existing else None)

    with transaction():
        if existing:
            execute(
                """
                UPDATE leadership
                SET full_name = %s,
                    designation = %s,
                    photo_file = %s,
                    short_intro = %s,
                    responsibilities = %s,
                    contact_info = %s,
                    display_order = %s
                WHERE leader_id = %s
                """,
                (
                    full_name,
                    designation,
                    photo_to_save,
                    short_intro,
                    responsibilities,
                    contact_info,
                    display_order,
                    leader_id,
                ),
            )
            log_audit(
                user_id=admin_user_id,
                action="UPDATE",
                table_name="leadership",
                record_id=leader_id,
                old_value={"full_name": existing["full_name"], "designation": existing["designation"]},
                new_value={"full_name": full_name, "designation": designation},
            )
            saved_id = leader_id
        else:
            res = execute(
                """
                INSERT INTO leadership
                    (full_name, designation, photo_file, short_intro, responsibilities, contact_info, display_order, is_active, created_by)
                VALUES (%s, %s, %s, %s, %s, %s, %s, TRUE, %s)
                """,
                (
                    full_name,
                    designation,
                    photo_to_save,
                    short_intro,
                    responsibilities,
                    contact_info,
                    display_order,
                    admin_user_id,
                ),
            )
            saved_id = res["lastrowid"]
            log_audit(
                user_id=admin_user_id,
                action="CREATE",
                table_name="leadership",
                record_id=saved_id,
                new_value={"full_name": full_name, "designation": designation},
            )

    invalidate_public_content_cache()
    return {"leader_id": saved_id, "full_name": full_name}, []


def toggle_leader_active(leader_id, admin_user_id):
    """Show or hide a leadership profile without deleting the record."""
    row = get_leader(leader_id)
    if not row:
        return _("Leadership profile not found.")
    old_active = bool(row["is_active"])
    new_active = not old_active
    with transaction():
        execute(
            "UPDATE leadership SET is_active = %s WHERE leader_id = %s",
            (new_active, leader_id),
        )
        log_audit(
            user_id=admin_user_id,
            action="TOGGLE_ACTIVE",
            table_name="leadership",
            record_id=leader_id,
            old_value={"is_active": old_active},
            new_value={"is_active": new_active},
        )
    invalidate_public_content_cache()
    return None


def list_activities(published_only=True, limit=100):
    """Return social welfare activities with attached photos (cached 60s for published)."""
    ck = _content_cache_key(("activities_pub", limit)) if published_only else None
    now = time.monotonic()
    if ck is not None:
        with _CONTENT_LOCK:
            hit = _CONTENT_CACHE.get(ck)
            if hit and (now - hit[0]) < _CONTENT_TTL:
                return list(hit[1])

    where_sql = "WHERE a.is_published = TRUE" if published_only else ""
    activities = query_all(
        f"""
        SELECT a.*, m.full_name AS created_by_name
        FROM society_activities a
        LEFT JOIN users u ON u.user_id = a.created_by
        LEFT JOIN members m ON m.member_id = u.member_id
        {where_sql}
        ORDER BY a.activity_date DESC, a.activity_id DESC
        LIMIT %s
        """,
        (limit,),
    )
    if not activities:
        return []

    act_ids = [a["activity_id"] for a in activities]
    placeholders = ",".join(["%s"] * len(act_ids))
    photos = query_all(
        f"""
        SELECT photo_id, activity_id, photo_file, caption, sort_order
        FROM activity_photos
        WHERE is_active = TRUE AND activity_id IN ({placeholders})
        ORDER BY sort_order ASC, photo_id ASC
        """,
        tuple(act_ids),
    )
    photo_map = {}
    for p in photos:
        photo_map.setdefault(p["activity_id"], []).append(p)
    for a in activities:
        a["photos"] = photo_map.get(a["activity_id"], [])
    if ck is not None:
        with _CONTENT_LOCK:
            _CONTENT_CACHE[ck] = (now, list(activities))
    return activities


def get_activity_photo(photo_id):
    """Fetch an activity photo row."""
    return query_one(
        "SELECT * FROM activity_photos WHERE photo_id = %s AND is_active = TRUE",
        (photo_id,),
    )


def create_activity(data, photo_files, upload_folder, allowed_exts, admin_user_id):
    """Create a social work activity + optional multiple photos after privacy check."""
    errors = []
    title = (data.get("title") or "").strip()
    description = (data.get("description") or "").strip()
    assistance_type = (data.get("assistance_type") or "").strip()
    beneficiary_category = (data.get("beneficiary_category") or "").strip()
    raw_date = (data.get("activity_date") or "").strip()
    raw_amount = (data.get("amount_spent") or "").strip()
    privacy_confirmed = str(data.get("privacy_confirmed") or "").lower() in ("1", "true", "on", "yes")
    is_published = str(data.get("is_published") or "1").lower() in ("1", "true", "on", "yes")

    if len(title) < 3 or len(title) > 150:
        errors.append(_("Activity title must be between 3 and 150 characters."))
    if len(description) < 10:
        errors.append(_("Please provide a clear description (at least 10 characters)."))
    if not assistance_type or len(assistance_type) > 80:
        errors.append(_("Please choose a valid type of assistance."))
    if not beneficiary_category or len(beneficiary_category) > 80:
        errors.append(_("Please choose a beneficiary category."))

    try:
        activity_date = datetime.strptime(raw_date, "%Y-%m-%d").date()
        if activity_date < date(2022, 1, 1) or activity_date > date.today():
            errors.append(_("Activity date must be between 2022-01-01 and today."))
    except ValueError:
        activity_date = None
        errors.append(_("Please enter a valid activity date."))

    amount_spent = None
    if raw_amount:
        try:
            from decimal import Decimal
            amount_spent = Decimal(raw_amount)
            if amount_spent < 0:
                errors.append(_("Amount spent cannot be negative."))
        except Exception:
            errors.append(_("Invalid amount spent."))

    if not privacy_confirmed:
        errors.append(_("Please confirm beneficiary privacy & permission before saving."))

    if errors:
        return None, errors

    saved_photos = []
    for pf in photo_files or []:
        if pf and getattr(pf, "filename", ""):
            fname, ferr = validate_and_save_upload(
                pf,
                upload_folder=upload_folder,
                prefix="activity",
                allowed_exts=allowed_exts,
                optional=True,
            )
            if ferr:
                return None, [ferr]
            if fname:
                saved_photos.append(fname)

    with transaction():
        res = execute(
            """
            INSERT INTO society_activities
                (title, description, activity_date, assistance_type, beneficiary_category,
                 amount_spent, privacy_confirmed, is_published, created_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                title,
                description,
                activity_date,
                assistance_type,
                beneficiary_category,
                amount_spent,
                privacy_confirmed,
                is_published,
                admin_user_id,
            ),
        )
        activity_id = res["lastrowid"]

        for idx, fname in enumerate(saved_photos):
            execute(
                """
                INSERT INTO activity_photos (activity_id, photo_file, caption, is_active, sort_order)
                VALUES (%s, %s, %s, TRUE, %s)
                """,
                (activity_id, fname, title[:180], idx),
            )

        log_audit(
            user_id=admin_user_id,
            action="CREATE",
            table_name="society_activities",
            record_id=activity_id,
            new_value={"title": title, "assistance_type": assistance_type, "photos": len(saved_photos)},
        )

    invalidate_public_content_cache()
    return {"activity_id": activity_id, "title": title}, []


def toggle_activity_published(activity_id, admin_user_id):
    """Publish or unpublish an activity from the public gallery."""
    row = query_one(
        "SELECT activity_id, is_published FROM society_activities WHERE activity_id = %s",
        (activity_id,),
    )
    if not row:
        return _("Activity not found.")
    old_pub = bool(row["is_published"])
    new_pub = not old_pub
    with transaction():
        execute(
            "UPDATE society_activities SET is_published = %s WHERE activity_id = %s",
            (new_pub, activity_id),
        )
        log_audit(
            user_id=admin_user_id,
            action="TOGGLE_PUBLISH",
            table_name="society_activities",
            record_id=activity_id,
            old_value={"is_published": old_pub},
            new_value={"is_published": new_pub},
        )
    invalidate_public_content_cache()
    return None


def get_all_site_content():
    """Return ordered site_content sections as a list and dict (cached 60s)."""
    ck = _content_cache_key("site_content")
    now = time.monotonic()
    if ck is not None:
        with _CONTENT_LOCK:
            hit = _CONTENT_CACHE.get(ck)
            if hit and (now - hit[0]) < _CONTENT_TTL:
                rows = hit[1]
                return list(rows), {r["section_key"]: r for r in rows}

    rows = query_all("SELECT * FROM site_content ORDER BY sort_order ASC, section_key ASC")
    if ck is not None:
        with _CONTENT_LOCK:
            _CONTENT_CACHE[ck] = (now, list(rows))
    return rows, {r["section_key"]: r for r in rows}


def update_site_content_bulk(updates, admin_user_id):
    """Update editable About Us / Guide content sections with audit logging."""
    with transaction():
        for section_key, item in updates.items():
            existing = query_one(
                "SELECT section_key, title, body FROM site_content WHERE section_key = %s",
                (section_key,),
            )
            if not existing:
                continue
            new_title = (item.get("title") or "").strip()
            new_body = (item.get("body") or "").strip()
            if not new_title or not new_body:
                continue
            if existing["title"] == new_title and existing["body"] == new_body:
                continue
            execute(
                """
                UPDATE site_content
                SET title = %s, body = %s, updated_by = %s
                WHERE section_key = %s
                """,
                (new_title[:150], new_body, admin_user_id, section_key),
            )
            log_audit(
                user_id=admin_user_id,
                action="UPDATE",
                table_name="site_content",
                record_id=None,
                old_value={"section_key": section_key, "title": existing["title"]},
                new_value={"section_key": section_key, "title": new_title},
            )
    invalidate_public_content_cache()


def submit_contact_inquiry(data):
    """Validate and save a public Contact Us inquiry."""
    errors = []
    sender_name = (data.get("sender_name") or "").strip()
    phone = (data.get("phone") or "").strip() or None
    email = (data.get("email") or "").strip() or None
    subject = (data.get("subject") or "").strip()
    message = (data.get("message") or "").strip()

    if len(sender_name) < 2 or len(sender_name) > 100:
        errors.append(_("Your name must be between 2 and 100 characters."))
    if phone and not re.fullmatch(r"[0-9+\-\s()]{7,20}", phone):
        errors.append(_("Please enter a valid contact phone number."))
    if email and (len(email) > 120 or "@" not in email):
        errors.append(_("Please enter a valid email address."))
    if len(subject) < 3 or len(subject) > 150:
        errors.append(_("Subject must be between 3 and 150 characters."))
    if len(message) < 10:
        errors.append(_("Message must be at least 10 characters."))

    if errors:
        return None, errors

    with transaction():
        res = execute(
            """
            INSERT INTO contact_inquiries (sender_name, phone, email, subject, message, status)
            VALUES (%s, %s, %s, %s, %s, 'NEW')
            """,
            (sender_name, phone, email, subject, message),
        )
    return {"inquiry_id": res["lastrowid"]}, []


def list_contact_inquiries(status=""):
    """List contact inquiries for Admin review."""
    where_sql = "WHERE 1=1"
    params = []
    st = (status or "").strip().upper()
    if st in ("NEW", "REVIEWED", "RESOLVED"):
        where_sql += " AND ci.status = %s"
        params.append(st)
    return query_all(
        f"""
        SELECT ci.*, rm.full_name AS reviewed_by_name
        FROM contact_inquiries ci
        LEFT JOIN users ru ON ru.user_id = ci.reviewed_by
        LEFT JOIN members rm ON rm.member_id = ru.member_id
        {where_sql}
        ORDER BY FIELD(ci.status, 'NEW', 'REVIEWED', 'RESOLVED'), ci.created_at DESC
        LIMIT 200
        """,
        tuple(params),
    )


def update_inquiry_status(inquiry_id, status, admin_note, admin_user_id):
    """Update inquiry status and internal admin note."""
    st = (status or "").strip().upper()
    if st not in ("NEW", "REVIEWED", "RESOLVED"):
        return _("Invalid inquiry status.")
    row = query_one("SELECT inquiry_id, status FROM contact_inquiries WHERE inquiry_id = %s", (inquiry_id,))
    if not row:
        return _("Inquiry not found.")
    note = (admin_note or "").strip()[:255] or None
    with transaction():
        execute(
            """
            UPDATE contact_inquiries
            SET status = %s, admin_note = %s, reviewed_by = %s
            WHERE inquiry_id = %s
            """,
            (st, note, admin_user_id, inquiry_id),
        )
        log_audit(
            user_id=admin_user_id,
            action="UPDATE_INQUIRY",
            table_name="contact_inquiries",
            record_id=inquiry_id,
            old_value={"status": row["status"]},
            new_value={"status": st, "admin_note": note},
        )
    return None
