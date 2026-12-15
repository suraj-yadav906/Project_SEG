"""Announcements routes: Admins post & archive, all logged-in members read."""

from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from flask_babel import gettext as _

from app.db import execute, query_all, query_one, transaction
from app.services.audit_service import log_audit
from app.services.auth_service import admin_required, login_required

announcements_bp = Blueprint("announcements", __name__, url_prefix="/announcements")


@announcements_bp.route("/", methods=["GET", "POST"])
@login_required
def index():
    """List announcements for members; allow Admins to post new ones."""
    is_admin = session.get("role") == "ADMIN"

    if request.method == "POST":
        if not is_admin:
            return redirect(url_for("announcements.index"))
        title = (request.form.get("title") or "").strip()
        body = (request.form.get("body") or "").strip()
        if len(title) < 3 or len(title) > 150:
            flash(_("Announcement title must be between 3 and 150 characters."), "danger")
        elif len(body) < 5:
            flash(_("Announcement message must be at least 5 characters."), "danger")
        else:
            with transaction():
                res = execute(
                    "INSERT INTO announcements (title, body, posted_by, is_active) VALUES (%s, %s, %s, TRUE)",
                    (title, body, session["user_id"]),
                )
                log_audit(
                    user_id=session["user_id"],
                    action="CREATE",
                    table_name="announcements",
                    record_id=res["lastrowid"],
                    new_value={"title": title},
                )
            flash(_("Announcement posted."), "success")
            return redirect(url_for("announcements.index"))

    where_sql = "1=1" if is_admin else "a.is_active = TRUE"
    rows = query_all(
        f"""
        SELECT
            a.announcement_id,
            a.title,
            a.body,
            a.is_active,
            a.created_at,
            m.full_name AS posted_by_name,
            m.member_code AS posted_by_code
        FROM announcements a
        JOIN users u ON u.user_id = a.posted_by
        JOIN members m ON m.member_id = u.member_id
        WHERE {where_sql}
        ORDER BY a.created_at DESC, a.announcement_id DESC
        """
    )
    return render_template(
        "announcements/index.html",
        announcements=rows,
        is_admin=is_admin,
    )


@announcements_bp.route("/<int:announcement_id>/toggle", methods=["POST"])
@admin_required
def toggle(announcement_id):
    """Archive or reactivate an announcement (never deleted)."""
    row = query_one(
        "SELECT announcement_id, is_active FROM announcements WHERE announcement_id = %s",
        (announcement_id,),
    )
    if not row:
        flash(_("Announcement not found."), "danger")
        return redirect(url_for("announcements.index"))

    old_active = bool(row["is_active"])
    new_active = not old_active
    with transaction():
        execute(
            "UPDATE announcements SET is_active = %s WHERE announcement_id = %s",
            (new_active, announcement_id),
        )
        log_audit(
            user_id=session["user_id"],
            action="TOGGLE_ACTIVE",
            table_name="announcements",
            record_id=announcement_id,
            old_value={"is_active": old_active},
            new_value={"is_active": new_active},
        )
    flash(_("Announcement visibility updated."), "success")
    return redirect(url_for("announcements.index"))
