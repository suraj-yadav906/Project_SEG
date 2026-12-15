"""Automated MySQL + uploads backup service synced to local and OneDrive folders."""

from datetime import datetime, timedelta
import gzip
import os
import shutil
import subprocess
import time
import zipfile

from app.services.audit_service import log_audit

WINDOWS_MYSQLDUMP_PATHS = [
    r"C:\Program Files\MySQL\MySQL Server 8.0\bin\mysqldump.exe",
    r"C:\Program Files\MySQL\MySQL Server 8.4\bin\mysqldump.exe",
    r"C:\Program Files\MySQL\MySQL Workbench 8.0\mysqldump.exe",
]


def find_mysqldump():
    """Locate mysqldump binary on PATH or standard Windows MySQL 8 install paths."""
    found = shutil.which("mysqldump")
    if found:
        return found
    for candidate in WINDOWS_MYSQLDUMP_PATHS:
        if os.path.isfile(candidate):
            return candidate
    return None


def _prune_old_backups(folder, retention_days):
    """Remove SEG backup files older than retention_days."""
    if not folder or not os.path.isdir(folder) or retention_days <= 0:
        return 0
    cutoff = time.time() - (retention_days * 86400)
    removed = 0
    for name in os.listdir(folder):
        if not name.startswith("seg_"):
            continue
        full = os.path.join(folder, name)
        if os.path.isfile(full) and os.path.getmtime(full) < cutoff:
            os.remove(full)
            removed += 1
    return removed


def create_mysql_backup(
    host,
    port,
    user,
    password,
    db_name,
    local_dir,
    onedrive_dir=None,
    uploads_dir=None,
    retention_days=30,
    acting_user_id=None,
):
    """
    Dump MySQL database (including triggers, routines, views) into .sql.gz,
    archive uploaded receipts/photos into .zip, and copy to OneDrive folder.
    Returns (result_dict, error_message_or_None).
    """
    mysqldump_bin = find_mysqldump()
    if not mysqldump_bin:
        return None, (
            "mysqldump executable was not found. Install MySQL Server 8.0 client tools "
            "or add mysqldump to PATH."
        )

    os.makedirs(local_dir, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    sql_gz_name = f"seg_db_{db_name}_{stamp}.sql.gz"
    sql_gz_path = os.path.join(local_dir, sql_gz_name)

    cmd = [
        mysqldump_bin,
        f"--host={host}",
        f"--port={port}",
        f"--user={user}",
        "--single-transaction",
        "--routines",
        "--triggers",
        "--default-character-set=utf8mb4",
        "--no-tablespaces",
        db_name,
    ]
    env = os.environ.copy()
    if password:
        env["MYSQL_PWD"] = password

    proc = subprocess.run(
        cmd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if proc.returncode != 0:
        err_msg = proc.stderr.decode("utf-8", errors="replace").strip() or "mysqldump failed."
        return None, err_msg

    with gzip.open(sql_gz_path, "wb") as gz_fh:
        gz_fh.write(proc.stdout)

    uploads_zip_name = None
    uploads_zip_path = None
    if uploads_dir and os.path.isdir(uploads_dir):
        uploads_zip_name = f"seg_uploads_{stamp}.zip"
        uploads_zip_path = os.path.join(local_dir, uploads_zip_name)
        with zipfile.ZipFile(uploads_zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for root, _dirs, files in os.walk(uploads_dir):
                for f in files:
                    if f == ".gitkeep":
                        continue
                    fp = os.path.join(root, f)
                    arcname = os.path.relpath(fp, uploads_dir)
                    zf.write(fp, arcname)

    onedrive_copied = False
    onedrive_error = None
    if onedrive_dir:
        try:
            os.makedirs(onedrive_dir, exist_ok=True)
            shutil.copy2(sql_gz_path, os.path.join(onedrive_dir, sql_gz_name))
            if uploads_zip_path and os.path.isfile(uploads_zip_path):
                shutil.copy2(uploads_zip_path, os.path.join(onedrive_dir, uploads_zip_name))
            _prune_old_backups(onedrive_dir, retention_days)
            onedrive_copied = True
        except Exception as exc:
            onedrive_error = str(exc)

    _prune_old_backups(local_dir, retention_days)

    if acting_user_id:
        try:
            log_audit(
                user_id=acting_user_id,
                action="DATABASE_BACKUP",
                table_name="system",
                record_id=None,
                new_value={
                    "sql_file": sql_gz_name,
                    "onedrive_synced": onedrive_copied,
                    "onedrive_dir": onedrive_dir or "",
                },
            )
        except Exception:
            pass

    return {
        "sql_file": sql_gz_name,
        "sql_path": sql_gz_path,
        "sql_size_kb": round(os.path.getsize(sql_gz_path) / 1024, 1),
        "uploads_file": uploads_zip_name,
        "onedrive_synced": onedrive_copied,
        "onedrive_dir": onedrive_dir,
        "onedrive_error": onedrive_error,
    }, None


def list_backups(folder):
    """List existing SEG backup files sorted newest first."""
    if not folder or not os.path.isdir(folder):
        return []
    items = []
    for name in os.listdir(folder):
        if not name.startswith("seg_"):
            continue
        full = os.path.join(folder, name)
        if not os.path.isfile(full):
            continue
        st = os.stat(full)
        items.append(
            {
                "filename": name,
                "size_kb": round(st.st_size / 1024, 1),
                "modified_at": datetime.fromtimestamp(st.st_mtime),
            }
        )
    items.sort(key=lambda x: x["modified_at"], reverse=True)
    return items
