#!/usr/bin/env bash
# Example encrypted backup: PostgreSQL + private APK storage.
# Adjust paths/database name. Run from cron and test restores regularly.
set -euo pipefail

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_DIR="/var/backups/pdf-licensing"
APP_DIR="/srv/pdf-licensing"
DB_NAME="${DB_NAME:-pdflicensing}"
GPG_RECIPIENT="${GPG_RECIPIENT:-licensing-backups@example.com}"

mkdir -p "$BACKUP_DIR"

pg_dump --format=custom --no-owner --dbname="$DB_NAME" \
  | gpg --batch --yes --encrypt --recipient "$GPG_RECIPIENT" \
  > "$BACKUP_DIR/db-$STAMP.dump.gpg"

tar -C "$APP_DIR" -czf - private_media \
  | gpg --batch --yes --encrypt --recipient "$GPG_RECIPIENT" \
  > "$BACKUP_DIR/media-$STAMP.tar.gz.gpg"

# Keep 30 daily backups; adjust retention to policy.
find "$BACKUP_DIR" -type f -mtime +30 -delete

echo "Backup complete: $STAMP"
