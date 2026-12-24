#!/bin/bash
# Backups of the platform's database. install.sh sets a nightly run up.
#
#   ./backup.sh                  dump, prove it restores, copy it off this server
#   ./backup.sh local            dump only; deploy.sh does this before every release
#   ./backup.sh restore FILE --yes   replace the live database with FILE
#
# This server may add backups to the bucket, but not read, change or delete them.
set -euo pipefail
cd "$(dirname "$0")"
umask 077
COMPOSE="docker compose -f docker-compose.prod.yml --env-file .env"
KEEP=5
MODE="${1:-full}"

exec 9>.backup.lock
flock -w 1800 9 || { echo "ERROR: another backup is still running." >&2; exit 1; }

fail() { echo "ERROR: $*" >&2; exit 1; }
site() { if [ -f site.conf ]; then sed -n "s/^$1=//p" site.conf | tail -1; fi; }
# $1 is run inside the database container, where the user and password are set.
db() { $COMPOSE exec -T db sh -c "$1"; }
sql() { db "psql -v ON_ERROR_STOP=1 -At -U \"\$POSTGRES_USER\" -d $1 -c \"$2\""; }
LIVE='"$POSTGRES_DB"'
load() { # database, file
  db "pg_restore --exit-on-error --no-owner -U \"\$POSTGRES_USER\" -d $1" < "$2"
}
facts() { # what must be the same after a restore
  sql "$1" "select (select version_num from alembic_version), (select count(*) from pg_tables where schemaname = 'public'), (select count(*) from pg_indexes where schemaname = 'public'), (select count(*) from pg_constraint)"
}

dump() {
  mkdir -p backups
  local size free
  size=$(sql "$LIVE" "select pg_database_size(current_database()) / 1024")
  free=$(df -Pk . | awk 'NR == 2 { print $4 }')
  # A full disk stops the live database, so stop well before that.
  [ "$free" -gt $((size * 3 + 1048576)) ] || fail "too little free disk space for a backup"
  FILE="backups/platform-$(date -u +%Y%m%dT%H%M%SZ).dump"
  db 'pg_dump -Fc -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$FILE.part"
  db 'pg_restore --list' < "$FILE.part" > /dev/null
  mv "$FILE.part" "$FILE"
  echo "Dumped $FILE ($(stat -c %s "$FILE") bytes)"
}

prove() { # restore it beside the live database, compare, and remove it again
  local before after
  sql postgres "drop database if exists backup_check" > /dev/null
  sql postgres "create database backup_check" > /dev/null
  trap 'sql postgres "drop database if exists backup_check" > /dev/null || true' EXIT
  load backup_check "$1"
  before=$(facts "$LIVE"); after=$(facts backup_check)
  [ "$before" = "$after" ] || fail "the backup does not restore to the same database: $before / $after"
  sql postgres "drop database backup_check" > /dev/null
  trap - EXIT
  echo "It restores: $after"
}

tidy() { ls -1t backups/platform-*.dump | tail -n +$((KEEP + 1)) | xargs -r rm --; rm -f backups/*.part; }

case "$MODE" in
  local) dump; tidy ;;
  full)
    BUCKET=$(site BACKUP_BUCKET)
    [ -n "$BUCKET" ] || fail "BACKUP_BUCKET is not set in site.conf"
    dump
    prove "$FILE"
    NAME=$(basename "$FILE")
    aws s3 cp --only-show-errors "$FILE" "s3://$BUCKET/daily/$NAME"
    if [ "$(date -u +%d)" = 01 ]; then aws s3 cp --only-show-errors "$FILE" "s3://$BUCKET/monthly/$NAME"; fi
    tidy
    # The platform tells administrators when this gets old.
    printf '{"last_ok": "%s", "bytes": %s}' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$(stat -c %s "$FILE")" \
      | $COMPOSE exec -T api sh -c 'cat > /app/data/backup-status.json'
    echo "=== Backup complete ==="
    ;;
  restore)
    SOURCE="${2:-}"
    [ -f "$SOURCE" ] || fail "no such file: $SOURCE"
    [ "${3:-}" = --yes ] || fail "this replaces the live database. Add --yes to go ahead."
    # Load it beside the live one first: a bad file changes nothing.
    sql postgres "drop database if exists incoming" > /dev/null
    sql postgres "create database incoming" > /dev/null
    load incoming "$SOURCE"
    facts incoming > /dev/null
    $COMPOSE stop api worker scheduler
    OLD="before_restore_$(date -u +%Y%m%d%H%M%S)"
    NAME=$(sql "$LIVE" "select current_database()")
    sql postgres "select pg_terminate_backend(pid) from pg_stat_activity where datname = '$NAME'" > /dev/null
    sql postgres "alter database $NAME rename to $OLD" > /dev/null
    sql postgres "alter database incoming rename to $NAME" > /dev/null
    $COMPOSE up -d --wait --wait-timeout 300
    echo "=== Restored. The replaced database is kept as $OLD ==="
    ;;
  *) fail "use: backup.sh [local | restore FILE --yes]" ;;
esac
