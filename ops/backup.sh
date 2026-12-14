#!/bin/sh
# Backs up the geotech database to Cloudflare R2 (`just backup`). pg_dump runs in
# the postgis container, in the custom format, and rclone uploads the dump as
# $BACKUP_REMOTE/<hostname>/<database>-<UTC time>.dump, for example
# r2:<bucket>/geotech-hub/<hostname>/geotech-20261210T111500Z.dump.
#
#   sh ops/backup.sh              dump, check and upload
#   sh ops/backup.sh --no-upload  dump and check only, and print where the dump is
#
# Run it from the repo root on the machine where the compose stack runs. On
# Windows, `just backup` runs it inside WSL, where Docker is. It reads
# BACKUP_REMOTE and the RCLONE_* settings from .env, and hands the rclone
# container only the RCLONE_* ones. It never deletes anything in R2: give the
# bucket a lifecycle rule that removes old dumps.
#
# To restore, download a dump (rclone copyto, or the Cloudflare dashboard) and
# feed it to pg_restore in the postgis container. Into a new database, to look
# at it next to the current one:
#
#   docker compose exec -T postgis sh -c 'createdb -U "$POSTGRES_USER" geotech_restored'
#   docker compose exec -T postgis sh -c 'pg_restore -U "$POSTGRES_USER" -d geotech_restored --no-owner --exit-on-error' <geotech-<UTC time>.dump
#
# Over the database itself: --clean drops each object before recreating it, and
# --single-transaction rolls the whole restore back if any step fails.
#
#   docker compose exec -T postgis sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner --clean --if-exists --single-transaction --exit-on-error' <geotech-<UTC time>.dump
set -eu

rclone_image=rclone/rclone:1.75.2

upload=true
case "${1:-}" in
    "") ;;
    --no-upload) upload=false ;;
    *)
        echo "usage: sh ops/backup.sh [--no-upload]" >&2
        exit 2
        ;;
esac

# The value .env gives a setting: its last line, without CR or surrounding quotes.
read_env_setting() {
    sed -n "s/^$1=//p" .env | tail -n 1 | tr -d '\r' | sed "s/^[\"']\(.*\)[\"']\$/\1/"
}

if [ ! -f .env ]; then
    echo "backup: no .env here. Run it from the repo root." >&2
    exit 1
fi
database=$(read_env_setting POSTGRES_DB)
backup_remote=$(read_env_setting BACKUP_REMOTE)
machine=$(hostname)
if $upload; then
    if [ -z "$backup_remote" ]; then
        echo "backup: set BACKUP_REMOTE in .env, as .env.example shows." >&2
        exit 1
    fi
    if ! grep -q '^RCLONE_CONFIG_R2_ACCESS_KEY_ID=.' .env; then
        echo "backup: set the RCLONE_CONFIG_R2_* settings in .env, as .env.example shows." >&2
        exit 1
    fi
fi

dump_dir=$(mktemp -d)
if $upload; then
    trap 'rm -rf "$dump_dir"' EXIT
fi
dump_name="${database}-$(date -u +%Y%m%dT%H%M%SZ).dump"
dump="$dump_dir/$dump_name"

# In the container, pg_dump is the server's own version and connects over its socket.
docker compose exec -T postgis sh -c \
    'pg_dump --format=custom --username="$POSTGRES_USER" --dbname="$POSTGRES_DB"' >"$dump"
# Reads the whole dump back, so a truncated or unreadable file stops here.
docker compose exec -T postgis pg_restore --file=/dev/null <"$dump"
echo "backup: dumped $database, $(du -h "$dump" | cut -f1)"

if ! $upload; then
    echo "$dump"
    exit 0
fi

# docker reads the RCLONE_* lines from stdin, so the keys reach no file and no
# command line. --config "": the remote comes from those settings alone, not from a config file.
grep '^RCLONE_' .env | tr -d '\r' |
    docker run --rm --env-file /dev/stdin --volume "$dump_dir:/backup:ro" "$rclone_image" \
        --config "" copyto "/backup/$dump_name" "$backup_remote/$machine/$dump_name"
echo "backup: uploaded $backup_remote/$machine/$dump_name"
