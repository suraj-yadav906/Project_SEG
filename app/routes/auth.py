"""Authentication routes: Member login, separate Admin login, self-registration, password change, and first-login profile setup."""

from datetime import date
from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_babel import gettext as _

from app import limiter
from app.services.audit_service import log_audit
from app.services.auth_service import (
    authenticate_user,
    change_own_password,
    is_safe_redirect_url,
    login_required,
)
from app.services.member_service import (
    get_member_by_id,
    submit_member_registration,
    verify_and_update_own_profile,
)
from app.services.public_content_service import get_all_site_content

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")


def _establish_user_session(user):
    """Store authenticated user identity and onboarding flags in session safely."""
    lang_pref = session.get("lang")
    session.clear()
    session.permanent = True
    if lang_pref:
        session["lang"] = lang_pref
    session["user_id"] = user["user_id"]
    session["member_id"] = user["member_id"]
    session["member_code"] = user["member_code"]
    session["full_name"] = user["full_name"]
    session["role"] = user["role"]
    session["must_change_password"] = bool(user["must_change_password"])
    session["profile_verified"] = bool(user.get("profile_verified", True))


@auth_bp.route("/login", methods=["GET", "POST"])
@limiter.limit("10 per minute", methods=["POST"])
def login():
    """Member (and general) login with Member ID (e.g. SEG-0001) and password."""
    if session.get("user_id"):
        if session.get("must_change_password"):
            return redirect(url_for("auth.change_password"))
        if not session.get("profile_verified", True):
            return redirect(url_for("auth.complete_profile"))
        if "dashboard.index" in current_app.view_functions:
            return redirect(url_for("dashboard.index"))
        return redirect(url_for("public.home"))

    member_code = ""
    next_url = request.args.get("next") or request.form.get("next", "")

    if request.method == "POST":
        member_code = request.form.get("member_code", "").strip().upper()
        password = request.form.get("password", "")

        if not member_code or not password:
            flash(_("Please enter both Member ID and password."), "danger")
            return render_template(
                "auth/login.html", member_code=member_code, next_url=next_url, admin_mode=False
            )

        user, error = authenticate_user(member_code, password, require_admin=False)
        if error:
            flash(error, "danger")
            return render_template(
                "auth/login.html", member_code=member_code, next_url=next_url, admin_mode=False
            )

        _establish_user_session(user)

        if session["must_change_password"]:
            flash(
                _("Welcome! For security, please change your temporary password before continuing."),
                "warning",
            )
            return redirect(url_for("auth.change_password"))

        if not session["profile_verified"]:
            flash(_("Please verify and complete your member profile to continue."), "info")
            return redirect(url_for("auth.complete_profile"))

        flash(_("Welcome back, %(name)s!", name=user["full_name"]), "success")
        if is_safe_redirect_url(next_url):
            return redirect(next_url)
        if "dashboard.index" in current_app.view_functions:
            return redirect(url_for("dashboard.index"))
        return redirect(url_for("public.home"))

    return render_template(
        "auth/login.html", member_code=member_code, next_url=next_url, admin_mode=False
    )


@auth_bp.route("/admin-login", methods=["GET", "POST"])
@limiter.limit("10 per minute", methods=["POST"])
def admin_login():
    """Separate, secure Administrator login endpoint."""
    if session.get("user_id") and session.get("role") == "ADMIN":
        return redirect(url_for("dashboard.index"))

    member_code = ""
    next_url = request.args.get("next") or request.form.get("next", "")

    if request.method == "POST":
        member_code = request.form.get("member_code", "").strip().upper()
        password = request.form.get("password", "")

        if not member_code or not password:
            flash(_("Please enter both Admin ID and password."), "danger")
            return render_template(
                "auth/login.html", member_code=member_code, next_url=next_url, admin_mode=True
            )

        user, error = authenticate_user(member_code, password, require_admin=True)
        if error:
            flash(error, "danger")
            return render_template(
                "auth/login.html", member_code=member_code, next_url=next_url, admin_mode=True
            )

        _establish_user_session(user)

        if session["must_change_password"]:
            flash(_("Please change your temporary Admin password before continuing."), "warning")
            return redirect(url_for("auth.change_password"))

        flash(_("Admin signed in: %(name)s.", name=user["full_name"]), "success")
        if is_safe_redirect_url(next_url):
            return redirect(next_url)
        return redirect(url_for("dashboard.index"))

    return render_template(
        "auth/login.html", member_code=member_code, next_url=next_url, admin_mode=True
    )


@auth_bp.route("/register", methods=["GET", "POST"])
@limiter.limit("10 per hour", methods=["POST"])
def register():
    """Public self-registration request form for new prospective SEG members."""
    if session.get("user_id"):
        return redirect(url_for("dashboard.index"))

    form_data = {
        "full_name": "",
        "fathers_name": "",
        "phone": "",
        "area_or_ward": "",
        "address": "",
        "requested_date": date.today().isoformat(),
        "notes": "",
    }
    if request.method == "POST":
        form_data = {k: request.form.get(k, "") for k in form_data}
        _res, errors = submit_member_registration(form_data)
        if errors:
            for err in errors:
                flash(err, "danger")
        else:
            flash(
                _("Registration request submitted! Once an SEG Admin approves it, you will receive your Member ID and temporary password."),
                "success",
            )
            return redirect(url_for("auth.login"))

    return render_template("auth/register.html", form_data=form_data)


@auth_bp.route("/first-login-guide")
def first_login_guide():
    """Public guide helping first-time members through login, password change, and profile verification."""
    _rows, content_map = get_all_site_content()
    guide = content_map.get("first_login_guide")
    return render_template("auth/first_login_guide.html", guide=guide)


@auth_bp.route("/logout", methods=["POST"])
@login_required
def logout():
    """Log out and clear session safely."""
    user_id = session.get("user_id")
    lang_pref = session.get("lang")
    try:
        log_audit(user_id=user_id, action="LOGOUT", table_name="users", record_id=user_id)
    except Exception:
        pass
    session.clear()
    if lang_pref:
        session["lang"] = lang_pref
    flash(_("You have been logged out."), "info")
    return redirect(url_for("auth.login"))


@auth_bp.route("/change-password", methods=["GET", "POST"])
@login_required
def change_password():
    """Allow user to change password; mandatory when must_change_password is set."""
    forced = bool(session.get("must_change_password"))
    if request.method == "POST":
        current_pw = request.form.get("current_password", "")
        new_pw = request.form.get("new_password", "")
        confirm_pw = request.form.get("confirm_password", "")

        err = change_own_password(session["user_id"], current_pw, new_pw, confirm_pw)
        if err:
            flash(err, "danger")
            return render_template("auth/change_password.html", forced=forced)

        session["must_change_password"] = False
        flash(_("Your password has been updated successfully."), "success")
        if not session.get("profile_verified", True):
            flash(_("Next step: please verify and complete your member profile."), "info")
            return redirect(url_for("auth.complete_profile"))
        if "dashboard.index" in current_app.view_functions:
            return redirect(url_for("dashboard.index"))
        return redirect(url_for("public.home"))

    return render_template("auth/change_password.html", forced=forced)


@auth_bp.route("/complete-profile", methods=["GET", "POST"])
@login_required
def complete_profile():
    """Verify and complete member profile on first login (or edit own contact details anytime)."""
    member = get_member_by_id(session["member_id"])
    forced = not session.get("profile_verified", True)
    form_data = {
        "full_name": "" if member["full_name"].startswith("Member SEG-") else member["full_name"],
        "fathers_name": "" if member["fathers_name"].lower() == "to be updated" else member["fathers_name"],
        "phone": member["phone"] or "",
        "area_or_ward": member["area_or_ward"] or "",
        "address": member.get("address") or "",
    }
    if request.method == "POST":
        form_data = {k: request.form.get(k, "") for k in form_data}
        errors = verify_and_update_own_profile(session["member_id"], session["user_id"], form_data)
        if errors:
            for err in errors:
                flash(err, "danger")
        else:
            session["profile_verified"] = True
            session["full_name"] = form_data["full_name"].strip()
            flash(_("Your profile is verified and saved! Welcome to your SEG dashboard."), "success")
            return redirect(url_for("dashboard.index"))

    return render_template(
        "auth/complete_profile.html",
        member=member,
        form_data=form_data,
        forced=forced,
    )
