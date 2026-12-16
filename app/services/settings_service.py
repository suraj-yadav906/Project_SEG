"""Read and update configurable SEG rules from the settings table with short TTL caching."""

from decimal import Decimal
import json
import threading
import time
from flask import current_app
from app.db import execute, query_all, query_one, transaction
from app.services.audit_service import log_audit

DEFAULT_SETTINGS = {
    "monthly_contribution": "50",
    "late_fine_amount": "25",
    "late_fine_after_day": "10",
    "dues_start_month": "2026-01-01",
    "large_expense_threshold": "2000",
    "max_failed_login_attempts": "5",
    "lockout_minutes": "15",
    "default_language": "en",
    "group_name": "Society Empowerment Group",
    "group_location": "Gorhand, Jharkhand",
    "founded_info": "Durga Puja 2022",
    "upi_vpa": "",
    "upi_payee_name": "Society Empowerment Group",
    "theme_primary": "#14532d",
    "theme_primary_dark": "#0f3d21",
    "theme_accent": "#d97706",
    "theme_bg": "#f4f7f5",
    "logo_filename": "",
    "contact_phone": "",
    "contact_email": "",
    "contact_address": "Gorhand, Jharkhand",
}

_CACHE_LOCK = threading.Lock()
_SETTINGS_CACHE = {}
_CACHE_TTL_SECONDS = 30.0


def _cache_key():
    try:
        cfg = current_app.config
        if cfg.get("TESTING"):
            return None
        return (id(current_app._get_current_object()), cfg.get("MYSQL_HOST"), cfg.get("MYSQL_DB"))
    except RuntimeError:
        return None


def invalidate_settings_cache():
    """Clear cached settings immediately after any admin update."""
    with _CACHE_LOCK:
        _SETTINGS_CACHE.clear()


def get_all_settings():
    """Return all settings as a dictionary, cached briefly to avoid repeated per-request queries."""
    key = _cache_key()
    now = time.monotonic()
    if key is not None:
        with _CACHE_LOCK:
            entry = _SETTINGS_CACHE.get(key)
            if entry and (now - entry[0]) < _CACHE_TTL_SECONDS:
                return dict(entry[1])

    settings = dict(DEFAULT_SETTINGS)
    try:
        rows = query_all("SELECT setting_key, setting_value FROM settings")
        for row in rows:
            settings[row["setting_key"]] = row["setting_value"]
        if key is not None:
            with _CACHE_LOCK:
                _SETTINGS_CACHE[key] = (now, dict(settings))
    except Exception:
        # Allow app startup or public error pages even if DB is temporarily unreachable
        pass
    return settings


def get_setting(key, default=None):
    """Fetch a single setting value by key from the cached settings map."""
    settings = get_all_settings()
    if key in settings:
        return settings[key]
    if default is not None:
        return default
    return DEFAULT_SETTINGS.get(key)


def get_decimal_setting(key):
    """Return a setting as a Decimal."""
    return Decimal(str(get_setting(key)))


def get_int_setting(key):
    """Return a setting as an integer."""
    return int(str(get_setting(key)))


def update_settings(updates, user_id):
    """Update multiple settings atomically and log each change in audit_log."""
    with transaction():
        for key, new_val in updates.items():
            existing = query_one(
                "SELECT setting_value FROM settings WHERE setting_key = %s",
                (key,),
            )
            if not existing:
                continue
            old_val = existing["setting_value"]
            new_str = str(new_val).strip()
            if old_val == new_str:
                continue
            execute(
                "UPDATE settings SET setting_value = %s WHERE setting_key = %s",
                (new_str, key),
            )
            log_audit(
                user_id=user_id,
                action="UPDATE",
                table_name="settings",
                record_id=None,
                old_value=json.dumps({"key": key, "value": old_val}),
                new_value=json.dumps({"key": key, "value": new_str}),
            )
    invalidate_settings_cache()
