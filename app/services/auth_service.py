"""Authentication, password policy, lockout, and role authorization helpers."""

from functools import wraps
import re
import secrets
import string
from urllib.parse import urlparse
from flask import abort, flash, redirect, request, session, url_for
from flask_babel import gettext as _
from werkzeug.security import check_password_hash, generate_password_hash

from app.db import execute, query_all, query_one, transaction
from app.services.audit_service import log_audit
from app.services.settings_service import get_int_setting


def is_safe_redirect_url(target):
    """Allow only relative same-host redirect paths to prevent open redirects."""
    if not target:
        return False
    parsed = urlparse(target)
    return parsed.scheme == "" and parsed.netloc == "" and target.startswith("/")


def validate_password_strength(password):
    """Ensure password has >= 8 chars, at least one letter and one digit."""
    if not password or len(password) < 8:
        return _("Password must be at least 8 characters long.")
    if not re.search(r"[A-Za-z]", password):
        return _("Password must contain at least one letter.")
    if not re.search(r"[0-9]", password):
        return _("Password must contain at least one number.")
    return None


def generate_temp_password(length=10):
    """Generate a readable temporary password that meets password policy."""
    letters = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz"
    digits = "23456789"
    chars = [
        secrets.choice(letters),
        secrets.choice(letters),
        secrets.choice(digits),
        secrets.choice(digits),
    ]
    pool = letters + digits
    chars.extend(secrets.choice(pool) for _ in range(length - 4))
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def login_required(fn):
    """Require an authenticated active session."""

    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("user_id"):
            flash(_("Please log in to continue."), "warning")
            return redirect(url_for("auth.login", next=request.path))
        return fn(*args, **kwargs)

    return wrapper


def role_required(*roles):
    """Require an authenticated session with one of the allowed roles."""

    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not session.get("user_id"):
                flash(_("Please log in to continue."), "warning")
                return redirect(url_for("auth.login", next=request.path))
            if session.get("role") not in roles:
                abort(403)
            return fn(*args, **kwargs)

        return wrapper

    return decorator


def admin_required(fn):
    """Shortcut decorator for ADMIN-only routes."""
    return role_required("ADMIN")(fn)


def get_user_by_member_code(member_code):
    """Fetch user + member record by normalized member_code."""
    code = (member_code or "").strip().upper()
    return query_one(
        """
        SELECT
            u.user_id,
            u.member_id,
            u.password_hash,
            u.role,
            u.is_active,
            u.must_change_password,
            u.profile_verified,
            u.failed_attempts,
            u.locked_until,
            (u.locked_until IS NOT NULL AND u.locked_until > NOW()) AS is_currently_locked,
            m.member_code,
            m.full_name,
            m.status AS member_status
        FROM users u
        JOIN members m ON m.member_id = u.member_id
        WHERE m.member_code = %s
        """,
        (code,),
    )


def authenticate_user(member_code, password, require_admin=False):
    """
    Verify member_code and password with timed lockout and audit logging.
    When require_admin=True, rejects non-ADMIN accounts cleanly.
    Returns (user_dict_or_None, error_message_or_None).
    """
    user = get_user_by_member_code(member_code)
    if not user:
        return None, _("Invalid Member ID or password.")

    if user["is_currently_locked"]:
        return None, _(
            "This account is temporarily locked due to repeated failed login attempts. "
            "Please wait or ask an SEG Admin to unlock it."
        )

    max_attempts = get_int_setting("max_failed_login_attempts")
    lockout_minutes = get_int_setting("lockout_minutes")

    if not check_password_hash(user["password_hash"], password or ""):
        new_attempts = int(user["failed_attempts"]) + 1
        if new_attempts >= max_attempts:
            execute(
                """
                UPDATE users
                SET failed_attempts = %s,
                    locked_until = DATE_ADD(NOW(), INTERVAL %s MINUTE)
                WHERE user_id = %s
                """,
                (new_attempts, lockout_minutes, user["user_id"]),
            )
            log_audit(
                user_id=user["user_id"],
                action="LOGIN_LOCKED",
                table_name="users",
                record_id=user["user_id"],
                new_value={
                    "failed_attempts": new_attempts,
                    "lockout_minutes": lockout_minutes,
                },
            )
            return None, _(
                "Account locked for %(mins)s minutes after %(max)s failed login attempts.",
                mins=lockout_minutes,
                max=max_attempts,
            )

        execute(
            "UPDATE users SET failed_attempts = %s, locked_until = NULL WHERE user_id = %s",
            (new_attempts, user["user_id"]),
        )
        log_audit(
            user_id=user["user_id"],
            action="LOGIN_FAILED",
            table_name="users",
            record_id=user["user_id"],
            new_value={"failed_attempts": new_attempts},
        )
        remaining = max_attempts - new_attempts
        return None, _(
            "Invalid Member ID or password. %(rem)s attempt(s) remaining before temporary lock.",
            rem=remaining,
        )

    if not user["is_active"] or user["member_status"] != "ACTIVE":
        return None, _(
            "Your account is inactive. Please contact an SEG Admin."
        )

    if require_admin and user["role"] != "ADMIN":
        log_audit(
            user_id=user["user_id"],
            action="ADMIN_LOGIN_DENIED",
            table_name="users",
            record_id=user["user_id"],
            new_value={"member_code": user["member_code"], "role": user["role"]},
        )
        return None, _("This secure Admin login is restricted to authorized SEG Administrators.")

    with transaction():
        execute(
            """
            UPDATE users
            SET failed_attempts = 0,
                locked_until = NULL,
                last_login = NOW()
            WHERE user_id = %s
            """,
            (user["user_id"],),
        )
        log_audit(
            user_id=user["user_id"],
            action="ADMIN_LOGIN" if require_admin else "LOGIN",
            table_name="users",
            record_id=user["user_id"],
            new_value={"member_code": user["member_code"]},
        )

    return user, None


def change_own_password(user_id, current_password, new_password, confirm_password):
    """Change the currently logged-in user's password after verifying current password."""
    user = query_one(
        "SELECT user_id, password_hash, must_change_password FROM users WHERE user_id = %s",
        (user_id,),
    )
    if not user:
        return _("User account not found.")

    if not check_password_hash(user["password_hash"], current_password or ""):
        return _("Current password is incorrect.")

    if new_password != confirm_password:
        return _("New password and confirmation do not match.")

    if current_password == new_password:
        return _("New password must be different from your current password.")

    policy_err = validate_password_strength(new_password)
    if policy_err:
        return policy_err

    new_hash = generate_password_hash(new_password)
    with transaction():
        execute(
            """
            UPDATE users
            SET password_hash = %s,
                must_change_password = FALSE,
                password_changed_at = NOW()
            WHERE user_id = %s
            """,
            (new_hash, user_id),
        )
        log_audit(
            user_id=user_id,
            action="CHANGE_PASSWORD",
            table_name="users",
            record_id=user_id,
        )
    return None


def list_all_users():
    """List all users joined with their member identity for Admin User Access."""
    return query_all(
        """
        SELECT
            u.user_id,
            u.member_id,
            u.role,
            u.is_active,
            u.must_change_password,
            u.profile_verified,
            u.failed_attempts,
            u.locked_until,
            (u.locked_until IS NOT NULL AND u.locked_until > NOW()) AS is_currently_locked,
            u.last_login,
            m.member_code,
            m.full_name,
            m.is_pre_generated,
            m.assigned_note,
            m.status AS member_status
        FROM users u
        JOIN members m ON m.member_id = u.member_id
        ORDER BY m.member_code ASC
        """
    )


def admin_reset_password(target_user_id, admin_user_id, custom_temp_password=None):
    """Reset a user's password, unlock them, and force password change on next login."""
    target = query_one(
        """
        SELECT u.user_id, m.member_code, m.full_name
        FROM users u
        JOIN members m ON m.member_id = u.member_id
        WHERE u.user_id = %s
        """,
        (target_user_id,),
    )
    if not target:
        return None, _("User not found.")

    temp_pw = (custom_temp_password or "").strip() or generate_temp_password()
    policy_err = validate_password_strength(temp_pw)
    if policy_err:
        return None, policy_err

    pw_hash = generate_password_hash(temp_pw)
    with transaction():
        execute(
            """
            UPDATE users
            SET password_hash = %s,
                must_change_password = TRUE,
                failed_attempts = 0,
                locked_until = NULL
            WHERE user_id = %s
            """,
            (pw_hash, target_user_id),
        )
        log_audit(
            user_id=admin_user_id,
            action="RESET_PASSWORD",
            table_name="users",
            record_id=target_user_id,
            new_value={"member_code": target["member_code"]},
        )

    return {"member_code": target["member_code"], "temp_password": temp_pw}, None


def _count_other_active_admins(exclude_user_id):
    row = query_one(
        """
        SELECT COUNT(*) AS cnt
        FROM users u
        JOIN members m ON m.member_id = u.member_id
        WHERE u.role = 'ADMIN'
          AND u.is_active = TRUE
          AND m.status = 'ACTIVE'
          AND u.user_id <> %s
        """,
        (exclude_user_id,),
    )
    return int(row["cnt"]) if row else 0


def admin_toggle_user_role(target_user_id, admin_user_id):
    """Switch a user between ADMIN and MEMBER, protecting the last active Admin."""
    target = query_one(
        "SELECT user_id, role FROM users WHERE user_id = %s", (target_user_id,)
    )
    if not target:
        return _("User not found.")

    old_role = target["role"]
    new_role = "MEMBER" if old_role == "ADMIN" else "ADMIN"
    if old_role == "ADMIN" and _count_other_active_admins(target_user_id) == 0:
        return _("Cannot demote the last active Admin.")

    with transaction():
        execute(
            "UPDATE users SET role = %s WHERE user_id = %s",
            (new_role, target_user_id),
        )
        log_audit(
            user_id=admin_user_id,
            action="UPDATE_ROLE",
            table_name="users",
            record_id=target_user_id,
            old_value={"role": old_role},
            new_value={"role": new_role},
        )
    return None


def admin_toggle_user_active(target_user_id, admin_user_id):
    """Enable or disable a user's login access, protecting the last active Admin."""
    target = query_one(
        "SELECT user_id, role, is_active FROM users WHERE user_id = %s",
        (target_user_id,),
    )
    if not target:
        return _("User not found.")

    old_active = bool(target["is_active"])
    new_active = not old_active
    if not new_active and target["role"] == "ADMIN" and _count_other_active_admins(target_user_id) == 0:
        return _("Cannot deactivate the last active Admin.")

    with transaction():
        execute(
            "UPDATE users SET is_active = %s WHERE user_id = %s",
            (new_active, target_user_id),
        )
        log_audit(
            user_id=admin_user_id,
            action="TOGGLE_USER_ACTIVE",
            table_name="users",
            record_id=target_user_id,
            old_value={"is_active": old_active},
            new_value={"is_active": new_active},
        )
    return None


def admin_unlock_user(target_user_id, admin_user_id):
    """Clear failed login attempts and unlock a locked user account."""
    target = query_one("SELECT user_id FROM users WHERE user_id = %s", (target_user_id,))
    if not target:
        return _("User not found.")
    with transaction():
        execute(
            "UPDATE users SET failed_attempts = 0, locked_until = NULL WHERE user_id = %s",
            (target_user_id,),
        )
        log_audit(
            user_id=admin_user_id,
            action="UNLOCK_USER",
            table_name="users",
            record_id=target_user_id,
        )
    return None
