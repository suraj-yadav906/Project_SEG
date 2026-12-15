#!/usr/bin/env bash
set -euo pipefail

# Daily backup script for SEG database + uploaded receipts.
# Requires ~/.my.cnf (chmod 600) with [mysqldump] user & password.

BACKUP_DIR="/opt/seg_backups"
DATE_TAG="$(date +%F_%H-%M)"
DB_NAME="society_empowerment"
UPLOADS_DIR="/opt/seg/uploads"

mkdir -p "$BACKUP_DIR"

# 1. Dump MySQL database consistently including triggers & views
mysqldump \
  --single-transaction \
  --routines \
  --triggers \
  --default-character-set=utf8mb4 \
  "$DB_NAME" | gzip > "$BACKUP_DIR/seg_db_${DATE_TAG}.sql.gz"

# 2. Archive uploaded receipt photos/PDFs
if [ -d "$UPLOADS_DIR" ]; then
  tar -czf "$BACKUP_DIR/seg_uploads_${DATE_TAG}.tar.gz" -C /opt/seg uploads
fi

# 3. Keep last 30 days of backups
find "$BACKUP_DIR" -type f -name "seg_*" -mtime +30 -delete

echo "Backup completed: $BACKUP_DIR/seg_db_${DATE_TAG}.sql.gz"
