#!/usr/bin/env bash
set -euo pipefail

BACKUP_FILE="${1:?usage: verify-database-backup.sh /path/to/dev.sqlite3}"
CONTAINER_NAME="${CONTAINER_NAME:-knowledge-points-test-app-1}"
STAMP="$(date +%Y%m%d-%H%M%S)"
TEMP_DB="/app/database/.knowledge-points-verify-$STAMP.sqlite3"

cleanup() {
  docker exec "$CONTAINER_NAME" rm -f "$TEMP_DB" >/dev/null 2>&1 || true
}
trap cleanup EXIT

docker cp "$BACKUP_FILE" "$CONTAINER_NAME:$TEMP_DB"
docker exec "$CONTAINER_NAME" python -c "import sqlite3; db=sqlite3.connect('$TEMP_DB'); result=db.execute('PRAGMA integrity_check').fetchone()[0]; tables=db.execute(\"SELECT COUNT(*) FROM sqlite_master WHERE type='table'\").fetchone()[0]; db.close(); assert result == 'ok', result; assert tables >= 20, tables; print('BACKUP_VERIFY_OK')"
