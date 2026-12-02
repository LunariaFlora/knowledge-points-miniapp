#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="${PROJECT_DIR:-/srv/knowledge-points}"
CONTAINER_NAME="${CONTAINER_NAME:-knowledge-points-test-app-1}"
BACKUP_ROOT="${BACKUP_ROOT:-/srv/knowledge-points-backups}"
RETENTION_DAYS="${RETENTION_DAYS:-30}"
STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP_DIR="$BACKUP_ROOT/$STAMP"
TEMP_DB="/app/database/.knowledge-points-backup-$STAMP.sqlite3"

mkdir -p "$BACKUP_DIR"
cleanup() {
  docker exec "$CONTAINER_NAME" rm -f "$TEMP_DB" >/dev/null 2>&1 || true
}
trap cleanup EXIT

docker exec "$CONTAINER_NAME" python -c "import sqlite3; source=sqlite3.connect('/app/database/dev.sqlite3'); target=sqlite3.connect('$TEMP_DB'); source.backup(target); result=target.execute('PRAGMA integrity_check').fetchone()[0]; target.close(); source.close(); assert result == 'ok', result"
docker cp "$CONTAINER_NAME:$TEMP_DB" "$BACKUP_DIR/dev.sqlite3"
cp "$PROJECT_DIR/deploy/compose.server-test.yaml" "$BACKUP_DIR/compose.server-test.yaml"
(cd "$BACKUP_DIR" && sha256sum dev.sqlite3 compose.server-test.yaml > SHA256SUMS)

find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d -name '20*' -mtime "+$RETENTION_DAYS" -exec rm -rf -- {} +
printf 'DATABASE_BACKUP_OK %s\n' "$BACKUP_DIR"
