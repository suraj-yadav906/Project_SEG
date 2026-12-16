"""Application configuration loaded from environment variables."""

import os
from datetime import timedelta
from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))
IS_VERCEL = bool(os.environ.get("VERCEL"))


def _resolve_writable_dir(env_key, default_rel, vercel_tmp_name):
    """Use /tmp on Vercel's read-only serverless filesystem."""
    raw = os.environ.get(env_key, "").strip()
    if IS_VERCEL:
        if raw and raw.startswith("/tmp"):
            return os.path.abspath(raw)
        return os.path.join("/tmp", vercel_tmp_name)
    return os.path.abspath(os.path.join(BASE_DIR, raw or default_rel))


class Config:
    """Base configuration shared across environments."""

    SECRET_KEY = os.environ.get("SECRET_KEY", "")
    DEBUG = False
    TESTING = False

    # Database settings
    MYSQL_HOST = os.environ.get("MYSQL_HOST", "127.0.0.1")
    MYSQL_PORT = int(os.environ.get("MYSQL_PORT", "3306"))
    MYSQL_USER = os.environ.get("MYSQL_USER", "root")
    MYSQL_PASSWORD = os.environ.get("MYSQL_PASSWORD", "")
    MYSQL_DB = os.environ.get("MYSQL_DB", "society_empowerment")
    MYSQL_SSL_CA = os.environ.get("MYSQL_SSL_CA", "").strip()
    MYSQL_SSL_CA_PEM = os.environ.get("MYSQL_SSL_CA_PEM", "").strip()
    MYSQL_SSL_ENABLED = (
        os.environ.get(
            "MYSQL_SSL_ENABLED",
            "true" if (MYSQL_SSL_CA or MYSQL_SSL_CA_PEM) else "false",
        ).lower()
        == "true"
    )

    # Session & Cookie Security
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = (
        os.environ.get("SESSION_COOKIE_SECURE", "false").lower() == "true"
    )
    PERMANENT_SESSION_LIFETIME = timedelta(
        minutes=int(os.environ.get("SESSION_TIMEOUT_MINUTES", "30"))
    )

    # CSRF
    WTF_CSRF_ENABLED = True
    WTF_CSRF_TIME_LIMIT = 3600

    # Uploads (stored outside static/web root; /tmp on Vercel)
    UPLOAD_FOLDER = _resolve_writable_dir("UPLOAD_FOLDER", "uploads", "seg_uploads")
    MAX_CONTENT_LENGTH = 5 * 1024 * 1024  # 5 MB
    ALLOWED_RECEIPT_EXTENSIONS = {"jpg", "jpeg", "png", "pdf"}
    ALLOWED_IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}

    # Automated SQL Backups (local + OneDrive synced folder)
    BACKUP_MYSQL_USER = os.environ.get("BACKUP_MYSQL_USER") or MYSQL_USER
    BACKUP_MYSQL_PASSWORD = os.environ.get("BACKUP_MYSQL_PASSWORD") or MYSQL_PASSWORD
    BACKUP_LOCAL_DIR = _resolve_writable_dir("BACKUP_LOCAL_DIR", "backups", "seg_backups")
    BACKUP_ONEDRIVE_DIR = os.environ.get(
        "BACKUP_ONEDRIVE_DIR",
        os.path.join(os.path.expanduser("~"), "OneDrive", "SEG_Backups"),
    )
    BACKUP_RETENTION_DAYS = int(os.environ.get("BACKUP_RETENTION_DAYS", "30"))

    # Logging
    LOG_DIR = _resolve_writable_dir("LOG_DIR", "logs", "seg_logs")

    # Rate Limiting
    RATELIMIT_STORAGE_URI = os.environ.get("RATELIMIT_STORAGE_URI", "memory://")
    RATELIMIT_HEADERS_ENABLED = True
    ENABLE_PROXY_FIX = os.environ.get("ENABLE_PROXY_FIX", "false").lower() == "true"

    # Internationalization
    BABEL_DEFAULT_LOCALE = "en"
    BABEL_TRANSLATION_DIRECTORIES = os.path.join(BASE_DIR, "app", "translations")
    LANGUAGES = ["en", "hi"]

    # Cache static CSS/JS/fonts in browser for 24 hours
    SEND_FILE_MAX_AGE_DEFAULT = 86400


class DevelopmentConfig(Config):
    """Local development configuration."""

    DEBUG = True
    SECRET_KEY = os.environ.get("SECRET_KEY") or "dev-only-insecure-key-change-me"


class TestingConfig(Config):
    """Automated pytest configuration."""

    TESTING = True
    DEBUG = False
    SECRET_KEY = "test-secret-key-for-pytest"
    WTF_CSRF_ENABLED = True
    RATELIMIT_ENABLED = False
    SESSION_COOKIE_SECURE = False


class ProductionConfig(Config):
    """Production configuration with strict security enforcement."""

    DEBUG = False
    SESSION_COOKIE_SECURE = True

    @classmethod
    def validate(cls):
        if not cls.SECRET_KEY or cls.SECRET_KEY.startswith("change-this") or len(cls.SECRET_KEY) < 32:
            raise RuntimeError(
                "SECRET_KEY must be set to a strong random value (at least 32 characters) in production."
            )
        if not cls.MYSQL_PASSWORD or cls.MYSQL_PASSWORD.startswith("change-this"):
            raise RuntimeError(
                "MYSQL_PASSWORD must be configured in production."
            )


CONFIG_MAP = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
}
