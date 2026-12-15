"""Standalone CLI script to run automated SEG MySQL + uploads backup to OneDrive.

Usage:
    python scripts/backup_to_onedrive.py
Suitable for Windows Task Scheduler (daily automated backup).
"""

import os
import sys

from dotenv import dotenv_values

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, BASE_DIR)

from app.services.backup_service import create_mysql_backup
from config import Config


def main():
    env_dev = dotenv_values(os.path.join(BASE_DIR, ".env"))
    host = os.environ.get("MYSQL_HOST") or env_dev.get("MYSQL_HOST") or Config.MYSQL_HOST
    port = int(os.environ.get("MYSQL_PORT") or env_dev.get("MYSQL_PORT") or Config.MYSQL_PORT)
    user = os.environ.get("BACKUP_MYSQL_USER") or env_dev.get("BACKUP_MYSQL_USER") or os.environ.get("MYSQL_USER") or env_dev.get("MYSQL_USER") or Config.MYSQL_USER
    password = os.environ.get("BACKUP_MYSQL_PASSWORD") or env_dev.get("BACKUP_MYSQL_PASSWORD") or os.environ.get("MYSQL_PASSWORD") or env_dev.get("MYSQL_PASSWORD") or Config.MYSQL_PASSWORD
    db_name = os.environ.get("MYSQL_DB") or env_dev.get("MYSQL_DB") or Config.MYSQL_DB

    local_dir = os.environ.get("BACKUP_LOCAL_DIR") or Config.BACKUP_LOCAL_DIR
    onedrive_dir = os.environ.get("BACKUP_ONEDRIVE_DIR") or Config.BACKUP_ONEDRIVE_DIR
    uploads_dir = os.path.abspath(os.path.join(BASE_DIR, env_dev.get("UPLOAD_FOLDER") or "uploads"))
    retention_days = int(os.environ.get("BACKUP_RETENTION_DAYS") or Config.BACKUP_RETENTION_DAYS)

    result, err = create_mysql_backup(
        host=host,
        port=port,
        user=user,
        password=password,
        db_name=db_name,
        local_dir=local_dir,
        onedrive_dir=onedrive_dir,
        uploads_dir=uploads_dir,
        retention_days=retention_days,
    )
    if err:
        print(f"[SEG BACKUP ERROR] {err}", file=sys.stderr)
        sys.exit(1)

    print(
        f"[SEG BACKUP OK] {result['sql_file']} ({result['sql_size_kb']} KB) | "
        f"OneDrive synced: {result['onedrive_synced']} -> {result['onedrive_dir']}"
    )


if __name__ == "__main__":
    main()
