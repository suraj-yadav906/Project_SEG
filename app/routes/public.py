"""Public pages: Home, About Us, Our Team, Our Activities, Donations, Financial Transparency, Contact Us, and public media."""

import os
from urllib.parse import urlparse
from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from flask_babel import gettext as _

from app.db import query_all, query_one
from app.services.donation_service import DONOR_TYPES, submit_external_donation
from app.services.finance_service import get_financial_summary
from app.services.public_content_service import (
    get_all_site_content,
    list_activities,
    list_leadership,
    submit_contact_inquiry,
)
from app.services.report_service import get_monthly_summary, get_yearly_summary
from app.services.settings_service import get_all_settings

public_bp = Blueprint("public", __name__)


def _safe_same_host_referrer(fallback_endpoint="public.home"):
    """Validate referrer belongs strictly to the same host before redirecting."""
    ref = request.referrer or ""
    if ref:
        parsed = urlparse(ref)
        if parsed.scheme in ("", "http", "https") and (
            not parsed.netloc or parsed.netloc == request.host
        ):
            path = parsed.path or "/"
            if parsed.query:
                path = f"{path}?{parsed.query}"
            return path
    return url_for(fallback_endpoint)


@public_bp.route("/")
def home():
    """Public landing page telling SEG's story with team/activity highlights (never leaks private member data)."""
    if session.get("user_id") and "dashboard.index" in current_app.view_functions:
        return redirect(url_for("dashboard.index"))

    summary = get_financial_summary()
    leaders = list_leadership(active_only=True)[:4]
    activities = list_activities(published_only=True, limit=3)
    _rows, content_map = get_all_site_content()
    return render_template(
        "public/home.html",
        summary=summary,
        leaders=leaders,
        activities=activities,
        content_map=content_map,
    )


@public_bp.route("/about")
def about():
    """Public About Us page presenting SEG history (2022), objectives, vision, and future plans."""
    sections, content_map = get_all_site_content()
    about_sections = [s for s in sections if s["section_key"] != "first_login_guide"]
    return render_template("public/about.html", about_sections=about_sections, content_map=content_map)


@public_bp.route("/team")
def team():
    """Public Our Team page displaying leadership profiles managed by Admin."""
    leaders = list_leadership(active_only=True)
    return render_template("public/team.html", leaders=leaders)


@public_bp.route("/activities")
def activities():
    """Public Our Activities & Impact Gallery showcasing verified social welfare work."""
    activity_list = list_activities(published_only=True, limit=100)
    return render_template("public/activities.html", activities=activity_list)


@public_bp.route("/donations", methods=["GET", "POST"])
def donations():
    """Public External Donor & Non-Member Donation page (kept separate from registered members)."""
    settings = get_all_settings()
    form_data = {
        "donor_name": "",
        "donor_type": "INDIVIDUAL",
        "organization_name": "",
        "phone": "",
        "email": "",
        "address": "",
        "amount": "",
        "donation_date": "",
        "purpose": "",
        "payment_method": "UPI",
        "reference_id": "",
        "remarks": "",
    }

    if request.method == "POST":
        form_data = {k: request.form.get(k, "") for k in form_data}
        result, errors = submit_external_donation(
            form_data, recorded_by_user_id=None, default_status="PENDING"
        )
        if errors:
            for err in errors:
                flash(err, "danger")
        else:
            flash(
                _(
                    "Thank you, %(name)s! Your donation record (%(rcpt)s) has been submitted for Admin verification.",
                    name=result["donor_name"],
                    rcpt=result["receipt_no"],
                ),
                "success",
            )
            return redirect(url_for("public.donations"))

    return render_template(
        "public/donations.html",
        settings=settings,
        donor_types=DONOR_TYPES,
        form_data=form_data,
    )


@public_bp.route("/transparency")
def transparency():
    """Public Financial Transparency dashboard showing aggregate totals without private member PII."""
    summary = get_financial_summary()
    yearly_rows = get_yearly_summary()
    monthly_rows = get_monthly_summary()[:12]
    category_rows = query_all(
        "SELECT category_name, expense_count, total_spent FROM v_expense_by_category ORDER BY total_spent DESC"
    )
    return render_template(
        "public/transparency.html",
        summary=summary,
        yearly_rows=yearly_rows,
        monthly_rows=monthly_rows,
        category_rows=category_rows,
    )


@public_bp.route("/contact", methods=["GET", "POST"])
def contact():
    """Public Contact Us page with inquiry submission form."""
    settings = get_all_settings()
    form_data = {
        "sender_name": "",
        "phone": "",
        "email": "",
        "subject": "",
        "message": "",
    }
    if request.method == "POST":
        form_data = {k: request.form.get(k, "") for k in form_data}
        _res, errors = submit_contact_inquiry(form_data)
        if errors:
            for err in errors:
                flash(err, "danger")
        else:
            flash(_("Thank you for reaching out! An SEG Admin will review your message shortly."), "success")
            return redirect(url_for("public.contact"))

    return render_template("public/contact.html", settings=settings, form_data=form_data)


@public_bp.route("/media/<string:kind>/<string:filename>")
def media_file(kind, filename):
    """Safely serve public branding logo, leadership photos, or published activity photos only."""
    safe_name = os.path.basename(filename)
    if safe_name != filename:
        abort(404)

    allowed = False
    if kind == "logo":
        row = query_one("SELECT setting_value FROM settings WHERE setting_key = 'logo_filename'")
        allowed = bool(row and row["setting_value"] == safe_name)
    elif kind == "leader":
        row = query_one(
            "SELECT leader_id FROM leadership WHERE photo_file = %s AND is_active = TRUE LIMIT 1",
            (safe_name,),
        )
        allowed = bool(row)
    elif kind == "activity":
        row = query_one(
            """
            SELECT ap.photo_id
            FROM activity_photos ap
            JOIN society_activities sa ON sa.activity_id = ap.activity_id
            WHERE ap.photo_file = %s AND ap.is_active = TRUE AND sa.is_published = TRUE
            LIMIT 1
            """,
            (safe_name,),
        )
        allowed = bool(row)

    if not allowed:
        abort(404)

    full_path = os.path.join(current_app.config["UPLOAD_FOLDER"], safe_name)
    if not os.path.isfile(full_path):
        abort(404)

    return send_from_directory(current_app.config["UPLOAD_FOLDER"], safe_name, as_attachment=False)


@public_bp.route("/set-language/<lang_code>", methods=["POST"])
def set_language(lang_code):
    """Switch interface language between English ('en') and Hindi ('hi')."""
    if lang_code in current_app.config.get("LANGUAGES", ["en", "hi"]):
        session["lang"] = lang_code
    return redirect(_safe_same_host_referrer("public.home"))


@public_bp.route("/health")
def health():
    """Simple health check endpoint for uptime monitoring."""
    try:
        row = query_one("SELECT 1 AS ok")
        db_ok = bool(row and row.get("ok") == 1)
    except Exception:
        db_ok = False
    status_code = 200 if db_ok else 503
    return jsonify({"status": "ok" if db_ok else "degraded", "database": db_ok}), status_code
