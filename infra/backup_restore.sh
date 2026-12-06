#!/usr/bin/env bash
set -euo pipefail

# CatalogIQ AI PostgreSQL backup & restore drill helper.
# Usage:
#   ./infra/backup_restore.sh backup [backup_dir]
#   ./infra/backup_restore.sh restore <dump_file>

CMD="${1:-}"
BACKUP_DIR="${2:-./backups}"
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.yml}"

case "$CMD" in
  backup)
    mkdir -p "$BACKUP_DIR"
    TS="$(date -u +%Y%m%dT%H%M%SZ)"
    OUT="${BACKUP_DIR}/catalogiq_pg_${TS}.dump"
    echo "Creating PostgreSQL custom-format backup at ${OUT}..."
    docker compose -f "$COMPOSE_FILE" exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$OUT"
    echo "Backup written: ${OUT} ($(wc -c < "$OUT") bytes)"
    ;;
  restore)
    DUMP_FILE="${2:-}"
    if [[ -z "$DUMP_FILE" || ! -f "$DUMP_FILE" ]]; then
      echo "Usage: $0 restore <dump_file>" >&2
      exit 1
    fi
    echo "Restoring PostgreSQL backup from ${DUMP_FILE}..."
    docker compose -f "$COMPOSE_FILE" exec -T postgres sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists' < "$DUMP_FILE"
    echo "Restore complete."
    ;;
  *)
    echo "Usage: $0 {backup [dir]|restore <dump_file>}" >&2
    exit 1
    ;;
esac
