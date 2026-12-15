"""Admin-only routes: User Access, Settings, and Audit Trail."""

from datetime import datetime
from decimal import Decimal, InvalidOperation
import math
import os
import re
from urllib.parse import quote
from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, send_from_directory, session, url_for
from flask_babel import gettext as _

from app.db import query_all, query_one
from app.services.auth_service import (
    admin_required,
    admin_reset_password,
    admin_toggle_user_active,
    admin_toggle_user_role,
    admin_unlock_user,
    list_all_users,
)
from app.services.backup_service import create_mysql_backup, list_backups
from app.services.finance_service import parse_year_month
from app.services.network import detect_lan_ip
from app.services.public_content_service import (
    ASSISTANCE_TYPES,
    BENEFICIARY_CATEGORIES,
    DESIGNATIONS,
    create_activity,
    get_all_site_content,
    get_leader,
    list_activities,
    list_contact_inquiries,
    list_leadership,
    save_leader,
    toggle_activity_published,
    toggle_leader_active,
    update_inquiry_status,
    update_site_content_bulk,
)
from app.services.settings_service import get_all_settings, update_settings
from app.services.upload_service import validate_and_save_upload

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


@admin_bp.route("/users")
@admin_required
def users():
    """List all user accounts for role, active status, lock, and password management."""
    user_rows = list_all_users()
    temp_reset = session.pop("last_temp_reset", None)
    return render_template("admin/users.html", users=user_rows, temp_reset=temp_reset)


@admin_bp.route("/users/<int:user_id>/reset-password", methods=["POST"])
@admin_required
def reset_password(user_id):
    """Reset a user's password to a temporary one (forced change on next login)."""
    custom_pw = request.form.get("temp_password", "")
    result, err = admin_reset_password(user_id, session["user_id"], custom_pw)
    if err:
        flash(err, "danger")
    else:
        session["last_temp_reset"] = result
        flash(
            _("Password reset for %(code)s. Share the temporary password shown below securely.", code=result["member_code"]),
            "success",
        )
    return redirect(url_for("admin.users"))


@admin_bp.route("/users/<int:user_id>/toggle-role", methods=["POST"])
@admin_required
def toggle_role(user_id):
    """Promote MEMBER to ADMIN or demote ADMIN to MEMBER."""
    err = admin_toggle_user_role(user_id, session["user_id"])
    if err:
        flash(err, "danger")
    else:
        flash(_("User role updated."), "success")
    return redirect(url_for("admin.users"))


@admin_bp.route("/users/<int:user_id>/toggle-active", methods=["POST"])
@admin_required
def toggle_active(user_id):
    """Enable or disable a user's login access."""
    err = admin_toggle_user_active(user_id, session["user_id"])
    if err:
        flash(err, "danger")
    else:
        flash(_("User login access updated."), "success")
    return redirect(url_for("admin.users"))


@admin_bp.route("/users/<int:user_id>/unlock", methods=["POST"])
@admin_required
def unlock_user(user_id):
    """Unlock a user account that was locked by repeated failed logins."""
    err = admin_unlock_user(user_id, session["user_id"])
    if err:
        flash(err, "danger")
    else:
        flash(_("User account unlocked."), "success")
    return redirect(url_for("admin.users"))


@admin_bp.route("/settings", methods=["GET", "POST"])
@admin_required
def settings():
    """View and update SEG financial and security settings (every change audited)."""
    current = get_all_settings()

    if request.method == "POST":
        errors = []
        updates = {}

        try:
            contrib = Decimal(str(request.form.get("monthly_contribution", "")).strip())
            if contrib <= 0 or contrib > Decimal("100000"):
                errors.append(_("Monthly contribution must be greater than 0."))
            else:
                updates["monthly_contribution"] = str(contrib.normalize())
        except (InvalidOperation, ValueError):
            errors.append(_("Invalid monthly contribution amount."))

        try:
            fine_amt = Decimal(str(request.form.get("late_fine_amount", "")).strip())
            if fine_amt < 0 or fine_amt > Decimal("100000"):
                errors.append(_("Late fine amount cannot be negative."))
            else:
                updates["late_fine_amount"] = str(fine_amt.normalize())
        except (InvalidOperation, ValueError):
            errors.append(_("Invalid late fine amount."))

        try:
            fine_day = int(str(request.form.get("late_fine_after_day", "")).strip())
            if fine_day < 1 or fine_day > 28:
                errors.append(_("Late fine cut-off day must be between 1 and 28."))
            else:
                updates["late_fine_after_day"] = str(fine_day)
        except ValueError:
            errors.append(_("Invalid late fine cut-off day."))

        dues_start = parse_year_month(request.form.get("dues_start_month", ""))
        if not dues_start:
            errors.append(_("Please choose a valid Dues Start Month."))
        else:
            updates["dues_start_month"] = dues_start.strftime("%Y-%m-%d")

        try:
            threshold = Decimal(str(request.form.get("large_expense_threshold", "")).strip())
            if threshold <= 0:
                errors.append(_("Large expense warning threshold must be greater than 0."))
            else:
                updates["large_expense_threshold"] = str(threshold.normalize())
        except (InvalidOperation, ValueError):
            errors.append(_("Invalid large expense threshold."))

        try:
            max_attempts = int(str(request.form.get("max_failed_login_attempts", "")).strip())
            if max_attempts < 3 or max_attempts > 20:
                errors.append(_("Max failed login attempts must be between 3 and 20."))
            else:
                updates["max_failed_login_attempts"] = str(max_attempts)
        except ValueError:
            errors.append(_("Invalid max failed login attempts."))

        try:
            lock_mins = int(str(request.form.get("lockout_minutes", "")).strip())
            if lock_mins < 1 or lock_mins > 120:
                errors.append(_("Lockout minutes must be between 1 and 120."))
            else:
                updates["lockout_minutes"] = str(lock_mins)
        except ValueError:
            errors.append(_("Invalid lockout minutes."))

        default_lang = request.form.get("default_language", "en").strip()
        if default_lang not in ("en", "hi"):
            errors.append(_("Default language must be English or Hindi."))
        else:
            updates["default_language"] = default_lang

        group_name = request.form.get("group_name", "").strip()
        group_location = request.form.get("group_location", "").strip()
        founded_info = request.form.get("founded_info", "").strip()
        if len(group_name) < 3 or len(group_name) > 100:
            errors.append(_("Group name must be 3 to 100 characters."))
        else:
            updates["group_name"] = group_name
        if len(group_location) < 2 or len(group_location) > 100:
            errors.append(_("Group location must be 2 to 100 characters."))
        else:
            updates["group_location"] = group_location
        if len(founded_info) < 2 or len(founded_info) > 100:
            errors.append(_("Founded info must be 2 to 100 characters."))
        else:
            updates["founded_info"] = founded_info

        upi_vpa = request.form.get("upi_vpa", "").strip()
        upi_payee_name = request.form.get("upi_payee_name", "").strip()
        if upi_vpa and not re.fullmatch(r"[A-Za-z0-9.\-_]{2,50}@[A-Za-z0-9]{2,30}", upi_vpa):
            errors.append(_("UPI ID must look like name@bank (for example, seggorhand@sbi)."))
        else:
            updates["upi_vpa"] = upi_vpa

        if upi_payee_name and (len(upi_payee_name) < 2 or len(upi_payee_name) > 80):
            errors.append(_("UPI payee name must be 2 to 80 characters."))
        else:
            updates["upi_payee_name"] = upi_payee_name or updates.get("group_name", "Society Empowerment Group")

        # Theme colors & public contact info
        hex_re = re.compile(r"^#[0-9A-Fa-f]{6}$")
        for color_key, label in (
            ("theme_primary", "Primary theme color"),
            ("theme_primary_dark", "Primary dark color"),
            ("theme_accent", "Accent color"),
            ("theme_bg", "Background tint color"),
        ):
            val = request.form.get(color_key, current.get(color_key, "")).strip()
            if val:
                if not hex_re.fullmatch(val):
                    errors.append(_("Invalid hex color for %(lbl)s.", lbl=label))
                else:
                    updates[color_key] = val.lower()

        updates["contact_phone"] = request.form.get("contact_phone", "").strip()[:30]
        updates["contact_email"] = request.form.get("contact_email", "").strip()[:100]
        updates["contact_address"] = request.form.get("contact_address", "Gorhand, Jharkhand").strip()[:100] or "Gorhand, Jharkhand"

        logo_file = request.files.get("logo_file")
        if logo_file and getattr(logo_file, "filename", ""):
            logo_saved, logo_err = validate_and_save_upload(
                logo_file,
                upload_folder=current_app.config["UPLOAD_FOLDER"],
                prefix="logo",
                allowed_exts=current_app.config["ALLOWED_IMAGE_EXTENSIONS"],
                optional=True,
            )
            if logo_err:
                errors.append(logo_err)
            elif logo_saved:
                updates["logo_filename"] = logo_saved

        if request.form.get("remove_logo") == "1":
            updates["logo_filename"] = ""

        if errors:
            for err in errors:
                flash(err, "danger")
        else:
            update_settings(updates, session["user_id"])
            flash(_("Settings updated and recorded in the audit log."), "success")
            return redirect(url_for("admin.settings"))

    return render_template("admin/settings.html", settings=current)


@admin_bp.route("/audit-log")
@admin_required
def audit_log():
    """Filterable write-once audit trail for Admins."""
    user_raw = request.args.get("user_id", "").strip()
    table_name = request.args.get("table_name", "").strip()
    date_from = request.args.get("date_from", "").strip()
    date_to = request.args.get("date_to", "").strip()
    try:
        page = int(request.args.get("page", "1"))
    except ValueError:
        page = 1

    where_parts = ["1=1"]
    params = []

    if user_raw:
        try:
            where_parts.append("a.user_id = %s")
            params.append(int(user_raw))
        except ValueError:
            pass

    if table_name:
        where_parts.append("a.table_name = %s")
        params.append(table_name)

    if date_from:
        try:
            datetime.strptime(date_from, "%Y-%m-%d")
            where_parts.append("DATE(a.created_at) >= %s")
            params.append(date_from)
        except ValueError:
            date_from = ""

    if date_to:
        try:
            datetime.strptime(date_to, "%Y-%m-%d")
            where_parts.append("DATE(a.created_at) <= %s")
            params.append(date_to)
        except ValueError:
            date_to = ""

    where_sql = " AND ".join(where_parts)
    per_page = 25

    cnt_row = query_one(
        f"SELECT COUNT(*) AS total FROM audit_log a WHERE {where_sql}",
        tuple(params),
    )
    total = int(cnt_row["total"]) if cnt_row else 0
    total_pages = max(1, math.ceil(total / per_page))
    page = max(1, min(page, total_pages))
    offset = (page - 1) * per_page

    logs = query_all(
        f"""
        SELECT
            a.*,
            m.member_code,
            m.full_name
        FROM audit_log a
        LEFT JOIN users u ON u.user_id = a.user_id
        LEFT JOIN members m ON m.member_id = u.member_id
        WHERE {where_sql}
        ORDER BY a.audit_id DESC
        LIMIT %s OFFSET %s
        """,
        tuple(params + [per_page, offset]),
    )

    users_list = list_all_users()
    tables_rows = query_all("SELECT DISTINCT table_name FROM audit_log ORDER BY table_name ASC")
    tables = [r["table_name"] for r in tables_rows]

    return render_template(
        "admin/audit_log.html",
        logs=logs,
        users_list=users_list,
        tables=tables,
        user_id=user_raw,
        table_name=table_name,
        date_from=date_from,
        date_to=date_to,
        page=page,
        total_pages=total_pages,
        total=total,
    )


@admin_bp.route("/phone-access")
@admin_required
def phone_access():
    """Show Mobile Data (Cloudflare Tunnel) and Wi-Fi LAN URLs + scannable QR codes."""
    lan_ip = detect_lan_ip()
    port = request.host.split(":")[1] if ":" in request.host else "5000"
    lan_url = f"http://{lan_ip}:{port}"

    tunnel_url = current_app.config.get("PUBLIC_TUNNEL_URL") or ""
    if not tunnel_url and request.host.endswith(".trycloudflare.com"):
        tunnel_url = f"https://{request.host}"

    whatsapp_share_url = ""
    if tunnel_url:
        msg = _(
            "SEG Gorhand Portal is live! Open this link on your phone to check your dues or pay via UPI: %(url)s",
            url=tunnel_url,
        )
        whatsapp_share_url = f"https://wa.me/?text={quote(msg)}"

    return render_template(
        "admin/phone_access.html",
        phone_url=tunnel_url or lan_url,
        lan_url=lan_url,
        tunnel_url=tunnel_url,
        whatsapp_share_url=whatsapp_share_url,
        lan_ip=lan_ip,
    )


@admin_bp.route("/team", methods=["GET", "POST"])
@admin_required
def manage_team():
    """Admin CRUD for Our Team / Leadership profiles."""
    edit_id = request.args.get("edit_id", type=int)
    editing = get_leader(edit_id) if edit_id else None

    if request.method == "POST":
        leader_id = request.form.get("leader_id", type=int)
        data = {
            "full_name": request.form.get("full_name", ""),
            "designation": request.form.get("designation", ""),
            "short_intro": request.form.get("short_intro", ""),
            "responsibilities": request.form.get("responsibilities", ""),
            "contact_info": request.form.get("contact_info", ""),
            "display_order": request.form.get("display_order", "0"),
        }
        _res, errors = save_leader(
            data=data,
            photo_file=request.files.get("photo_file"),
            upload_folder=current_app.config["UPLOAD_FOLDER"],
            allowed_exts=current_app.config["ALLOWED_IMAGE_EXTENSIONS"],
            admin_user_id=session["user_id"],
            leader_id=leader_id,
        )
        if errors:
            for err in errors:
                flash(err, "danger")
        else:
            flash(_("Leadership profile saved."), "success")
            return redirect(url_for("admin.manage_team"))

    leaders = list_leadership(active_only=False)
    return render_template(
        "admin/team.html",
        leaders=leaders,
        designations=DESIGNATIONS,
        editing=editing,
    )


@admin_bp.route("/team/<int:leader_id>/toggle", methods=["POST"])
@admin_required
def toggle_team_member(leader_id):
    """Show or hide a leadership profile."""
    err = toggle_leader_active(leader_id, session["user_id"])
    flash(err or _("Leadership profile visibility updated."), "danger" if err else "success")
    return redirect(url_for("admin.manage_team"))


@admin_bp.route("/activities", methods=["GET", "POST"])
@admin_required
def manage_activities():
    """Admin management for Social Work Activities & Impact Gallery."""
    if request.method == "POST":
        data = {
            "title": request.form.get("title", ""),
            "description": request.form.get("description", ""),
            "activity_date": request.form.get("activity_date", ""),
            "assistance_type": request.form.get("assistance_type", ""),
            "beneficiary_category": request.form.get("beneficiary_category", ""),
            "amount_spent": request.form.get("amount_spent", ""),
            "privacy_confirmed": bool(request.form.get("privacy_confirmed")),
            "is_published": bool(request.form.get("is_published")),
        }
        _res, errors = create_activity(
            data=data,
            photo_files=request.files.getlist("photos"),
            upload_folder=current_app.config["UPLOAD_FOLDER"],
            allowed_exts=current_app.config["ALLOWED_IMAGE_EXTENSIONS"],
            admin_user_id=session["user_id"],
        )
        if errors:
            for err in errors:
                flash(err, "danger")
        else:
            flash(_("Social activity published to the gallery."), "success")
            return redirect(url_for("admin.manage_activities"))

    activities = list_activities(published_only=False, limit=100)
    return render_template(
        "admin/activities.html",
        activities=activities,
        assistance_types=ASSISTANCE_TYPES,
        beneficiary_categories=BENEFICIARY_CATEGORIES,
    )


@admin_bp.route("/activities/<int:activity_id>/toggle", methods=["POST"])
@admin_required
def toggle_activity(activity_id):
    """Publish or unpublish a social activity."""
    err = toggle_activity_published(activity_id, session["user_id"])
    flash(err or _("Activity publication status updated."), "danger" if err else "success")
    return redirect(url_for("admin.manage_activities"))


@admin_bp.route("/content", methods=["GET", "POST"])
@admin_required
def manage_content():
    """Admin CMS for About Us history, aim, vision, long-term goals, and first-login guide."""
    sections, _cmap = get_all_site_content()
    if request.method == "POST":
        updates = {}
        for sec in sections:
            k = sec["section_key"]
            updates[k] = {
                "title": request.form.get(f"title_{k}", sec["title"]),
                "body": request.form.get(f"body_{k}", sec["body"]),
            }
        update_site_content_bulk(updates, session["user_id"])
        flash(_("Society history, goals, and guide updated."), "success")
        return redirect(url_for("admin.manage_content"))

    return render_template("admin/content.html", sections=sections)


@admin_bp.route("/inquiries", methods=["GET", "POST"])
@admin_required
def manage_inquiries():
    """Review public Contact Us messages."""
    if request.method == "POST":
        inquiry_id = request.form.get("inquiry_id", type=int)
        status = request.form.get("status", "REVIEWED")
        admin_note = request.form.get("admin_note", "")
        err = update_inquiry_status(inquiry_id, status, admin_note, session["user_id"])
        flash(err or _("Inquiry updated."), "danger" if err else "success")
        return redirect(url_for("admin.manage_inquiries"))

    status_filter = request.args.get("status", "").strip().upper()
    rows = list_contact_inquiries(status=status_filter)
    return render_template("admin/inquiries.html", inquiries=rows, status_filter=status_filter)


@admin_bp.route("/backups", methods=["GET", "POST"])
@admin_required
def manage_backups():
    """Admin SQL Backup & OneDrive Sync console."""
    local_dir = current_app.config["BACKUP_LOCAL_DIR"]
    onedrive_dir = current_app.config["BACKUP_ONEDRIVE_DIR"]

    if request.method == "POST":
        res, err = create_mysql_backup(
            host=current_app.config["MYSQL_HOST"],
            port=current_app.config["MYSQL_PORT"],
            user=current_app.config.get("BACKUP_MYSQL_USER") or current_app.config["MYSQL_USER"],
            password=current_app.config.get("BACKUP_MYSQL_PASSWORD") or current_app.config["MYSQL_PASSWORD"],
            db_name=current_app.config["MYSQL_DB"],
            local_dir=local_dir,
            onedrive_dir=onedrive_dir,
            uploads_dir=current_app.config["UPLOAD_FOLDER"],
            retention_days=current_app.config["BACKUP_RETENTION_DAYS"],
            acting_user_id=session["user_id"],
        )
        if err:
            flash(_("Backup failed: %(err)s", err=err), "danger")
        else:
            msg = _("Backup created: %(file)s (%(kb)s KB).", file=res["sql_file"], kb=res["sql_size_kb"])
            if res["onedrive_synced"]:
                msg += " " + _("Synced to OneDrive folder.")
            elif res["onedrive_error"]:
                msg += " " + _("OneDrive copy note: %(e)s", e=res["onedrive_error"])
            flash(msg, "success")
        return redirect(url_for("admin.manage_backups"))

    local_files = list_backups(local_dir)
    onedrive_files = list_backups(onedrive_dir)
    return render_template(
        "admin/backups.html",
        local_dir=local_dir,
        onedrive_dir=onedrive_dir,
        local_files=local_files,
        onedrive_files=onedrive_files,
    )


@admin_bp.route("/backups/download/<string:filename>")
@admin_required
def download_backup(filename):
    """Download a generated local backup file securely."""
    safe_name = os.path.basename(filename)
    if safe_name != filename or not safe_name.startswith("seg_"):
        abort(404)
    local_dir = current_app.config["BACKUP_LOCAL_DIR"]
    if not os.path.isfile(os.path.join(local_dir, safe_name)):
        abort(404)
    return send_from_directory(local_dir, safe_name, as_attachment=True)
