"""Flask application factory, extensions, security headers, and logging."""

import logging
from logging.handlers import RotatingFileHandler
import os
import threading
import time
from flask import Flask, current_app, flash, redirect, render_template, request, session, url_for
from flask_babel import Babel, gettext as _
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_wtf.csrf import CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix

from config import CONFIG_MAP
from app.db import close_db, query_one
from app.services.formatters import format_date_dmy, format_inr, format_month_label
from app.services.settings_service import get_all_settings

csrf = CSRFProtect()
limiter = Limiter(key_func=get_remote_address)
babel = Babel()


def select_locale():
    """Choose active UI language from session or database default."""
    lang = session.get("lang")
    if lang in current_app.config.get("LANGUAGES", ["en", "hi"]):
        return lang
    settings = get_all_settings()
    default_lang = settings.get("default_language", "en")
    if default_lang in current_app.config.get("LANGUAGES", ["en", "hi"]):
        return default_lang
    return "en"


def _configure_logging(app):
    """Write warnings and errors to rotating log files, or stdout on read-only hosts."""
    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    )
    use_stream_only = bool(os.environ.get("VERCEL"))
    if not use_stream_only:
        try:
            os.makedirs(app.config["LOG_DIR"], exist_ok=True)
            log_path = os.path.join(app.config["LOG_DIR"], "seg_app.log")
            handler = RotatingFileHandler(
                log_path, maxBytes=2 * 1024 * 1024, backupCount=5, encoding="utf-8"
            )
            handler.setLevel(logging.INFO)
            handler.setFormatter(formatter)
            if not any(
                isinstance(h, RotatingFileHandler) and h.baseFilename == handler.baseFilename
                for h in app.logger.handlers
            ):
                app.logger.addHandler(handler)
        except OSError:
            use_stream_only = True

    if use_stream_only:
        if not any(isinstance(h, logging.StreamHandler) for h in app.logger.handlers):
            stream_handler = logging.StreamHandler()
            stream_handler.setLevel(logging.INFO)
            stream_handler.setFormatter(formatter)
            app.logger.addHandler(stream_handler)

    app.logger.setLevel(logging.INFO)


def _register_security_headers(app):
    """Attach HTTP security headers on every response."""

    @app.after_request
    def add_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault(
            "Referrer-Policy", "strict-origin-when-cross-origin"
        )
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
        )
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self' 'unsafe-inline'; "
            "font-src 'self' data:; "
            "img-src 'self' data:; "
            "frame-ancestors 'self'; "
            "base-uri 'self'; "
            "form-action 'self';",
        )
        if request.endpoint == "static":
            response.headers.pop("Vary", None)
            if "vendor/" in (request.path or ""):
                response.headers["Cache-Control"] = "public, max-age=31536000, s-maxage=31536000, immutable"
            else:
                response.headers["Cache-Control"] = "public, max-age=86400, s-maxage=86400"
        elif session.get("user_id"):
            response.headers.setdefault(
                "Cache-Control", "no-store, no-cache, must-revalidate, private"
            )
        if not app.debug and app.config.get("SESSION_COOKIE_SECURE"):
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response


_GUARD_CACHE_LOCK = threading.Lock()
_GUARD_CACHE = {}
_BADGE_CACHE = {}


def _register_session_guard(app):
    """Verify active account status and enforce mandatory password change."""

    exempt_endpoints = {
        "static",
        "public.home",
        "public.about",
        "public.team",
        "public.activities",
        "public.donations",
        "public.transparency",
        "public.contact",
        "public.media_file",
        "public.set_language",
        "public.health",
        "auth.logout",
        "auth.change_password",
        "auth.complete_profile",
        "auth.first_login_guide",
    }

    @app.before_request
    def enforce_session_guard():
        if request.endpoint in {
            "static",
            "public.set_language",
            "public.health",
            "public.media_file",
        }:
            return None
        user_id = session.get("user_id")
        if not user_id:
            return None

        row = None
        use_cache = not app.config.get("TESTING") and request.method == "GET"
        now = time.monotonic()
        ck = (id(app), user_id)
        if use_cache:
            with _GUARD_CACHE_LOCK:
                hit = _GUARD_CACHE.get(ck)
                if hit and (now - hit[0]) < 10.0:
                    row = hit[1]

        if row is None:
            row = query_one(
                """
                SELECT
                    u.role,
                    u.is_active,
                    u.must_change_password,
                    u.profile_verified,
                    m.member_code,
                    m.full_name,
                    m.status AS member_status
                FROM users u
                JOIN members m ON m.member_id = u.member_id
                WHERE u.user_id = %s
                """,
                (user_id,),
            )
            if use_cache and row:
                with _GUARD_CACHE_LOCK:
                    _GUARD_CACHE[ck] = (now, row)

        if not row or not row["is_active"] or row["member_status"] != "ACTIVE":
            with _GUARD_CACHE_LOCK:
                _GUARD_CACHE.pop(ck, None)
            lang_pref = session.get("lang")
            session.clear()
            if lang_pref:
                session["lang"] = lang_pref
            flash(_("Your account is inactive. Please contact an SEG Admin."), "warning")
            return redirect(url_for("auth.login"))

        session["role"] = row["role"]
        session["member_code"] = row["member_code"]
        session["full_name"] = row["full_name"]
        session["must_change_password"] = bool(row["must_change_password"])
        session["profile_verified"] = bool(row.get("profile_verified", True))

        if session["must_change_password"] and request.endpoint not in exempt_endpoints:
            flash(_("Please change your temporary password before continuing."), "warning")
            return redirect(url_for("auth.change_password"))
        if not session["profile_verified"] and request.endpoint not in exempt_endpoints:
            flash(_("Please verify and complete your member profile before continuing."), "info")
            return redirect(url_for("auth.complete_profile"))
        return None


def _register_error_handlers(app):
    """Render user-friendly error pages without leaking internal stack traces."""

    @app.errorhandler(400)
    def bad_request(_err):
        return (
            render_template(
                "errors/error.html",
                code=400,
                title=_("Bad Request"),
                message=_("The submitted request could not be processed. Please try again."),
            ),
            400,
        )

    @app.errorhandler(403)
    def forbidden(_err):
        return (
            render_template(
                "errors/error.html",
                code=403,
                title=_("Access Denied"),
                message=_("You do not have permission to view this page."),
            ),
            403,
        )

    @app.errorhandler(404)
    def not_found(_err):
        return (
            render_template(
                "errors/error.html",
                code=404,
                title=_("Page Not Found"),
                message=_("The page you requested does not exist."),
            ),
            404,
        )

    @app.errorhandler(413)
    def file_too_large(_err):
        return (
            render_template(
                "errors/error.html",
                code=413,
                title=_("File Too Large"),
                message=_("Uploaded file exceeds the 5 MB size limit."),
            ),
            413,
        )

    @app.errorhandler(429)
    def too_many_requests(_err):
        return (
            render_template(
                "errors/error.html",
                code=429,
                title=_("Too Many Attempts"),
                message=_("Too many requests in a short time. Please wait a few minutes and try again."),
            ),
            429,
        )

    @app.errorhandler(500)
    def internal_error(err):
        app.logger.exception("Unhandled server error on %s: %s", request.path, err)
        return (
            render_template(
                "errors/error.html",
                code=500,
                title=_("Something Went Wrong"),
                message=_("An unexpected error occurred. Please contact an SEG admin if this continues."),
            ),
            500,
        )


def create_app(config_name=None):
    """Create and configure the Flask application."""
    env_name = config_name or os.environ.get("FLASK_ENV", "development")
    cfg_class = CONFIG_MAP.get(env_name, CONFIG_MAP["development"])
    if env_name == "production":
        cfg_class.validate()

    app = Flask(__name__)
    app.config.from_object(cfg_class)

    # Support reverse proxy headers in production (nginx -> gunicorn) or local Cloudflare tunnel
    if env_name == "production" or app.config.get("ENABLE_PROXY_FIX"):
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    try:
        os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    except OSError:
        fallback_uploads = os.path.join("/tmp", "seg_uploads")
        os.makedirs(fallback_uploads, exist_ok=True)
        app.config["UPLOAD_FOLDER"] = fallback_uploads
    _configure_logging(app)

    csrf.init_app(app)
    limiter.init_app(app)
    babel.init_app(app, locale_selector=select_locale)

    app.teardown_appcontext(close_db)

    # Template filters & helpers
    app.jinja_env.filters["inr"] = format_inr
    app.jinja_env.filters["month_label"] = format_month_label
    app.jinja_env.filters["dmy"] = format_date_dmy

    @app.context_processor
    def inject_globals():
        is_admin = session.get("role") == "ADMIN"
        pending_claims = 0
        pending_regs = 0
        pending_donations = 0
        new_inquiries = 0
        if is_admin:
            now = time.monotonic()
            bkey = id(app)
            cached_badges = None
            if not app.config.get("TESTING") and request.method == "GET":
                with _GUARD_CACHE_LOCK:
                    hit = _BADGE_CACHE.get(bkey)
                    if hit and (now - hit[0]) < 10.0:
                        cached_badges = hit[1]
            if cached_badges is not None:
                pending_claims, pending_regs, pending_donations, new_inquiries = cached_badges
            else:
                try:
                    counts = query_one(
                        """
                        SELECT
                            (SELECT COUNT(*) FROM payment_claims WHERE status = 'PENDING') AS pending_claims,
                            (SELECT COUNT(*) FROM member_registrations WHERE status = 'PENDING') AS pending_regs,
                            (SELECT COUNT(*) FROM external_donations WHERE status = 'PENDING') AS pending_donations,
                            (SELECT COUNT(*) FROM contact_inquiries WHERE status = 'NEW') AS new_inquiries
                        """
                    )
                    if counts:
                        pending_claims = int(counts["pending_claims"] or 0)
                        pending_regs = int(counts["pending_regs"] or 0)
                        pending_donations = int(counts["pending_donations"] or 0)
                        new_inquiries = int(counts["new_inquiries"] or 0)
                        if not app.config.get("TESTING"):
                            with _GUARD_CACHE_LOCK:
                                _BADGE_CACHE[bkey] = (
                                    now,
                                    (pending_claims, pending_regs, pending_donations, new_inquiries),
                                )
                except Exception:
                    pass
        return {
            "app_settings": get_all_settings(),
            "current_lang": select_locale(),
            "has_endpoint": lambda ep: ep in app.view_functions,
            "pending_claims_count": pending_claims,
            "pending_registrations_count": pending_regs,
            "pending_donations_count": pending_donations,
            "new_inquiries_count": new_inquiries,
        }

    # Register blueprints
    from app.routes.public import public_bp
    from app.routes.auth import auth_bp
    from app.routes.admin import admin_bp
    from app.routes.members import members_bp
    from app.routes.contributions import contributions_bp
    from app.routes.donations import donations_bp
    from app.routes.expenses import expenses_bp
    from app.routes.dashboard import dashboard_bp
    from app.routes.reports import reports_bp
    from app.routes.announcements import announcements_bp

    app.register_blueprint(public_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(members_bp)
    app.register_blueprint(contributions_bp)
    app.register_blueprint(donations_bp)
    app.register_blueprint(expenses_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(reports_bp)
    app.register_blueprint(announcements_bp)

    _register_session_guard(app)
    _register_security_headers(app)
    _register_error_handlers(app)

    return app
