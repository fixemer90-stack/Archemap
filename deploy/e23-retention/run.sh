#!/bin/sh
# Fixed SQL, fixed login per mode, no inherited libpq or application settings.
set -eu
[ "$#" -eq 2 ] || exit 2
case "$1" in
    expire) role=e23_expiry ;;
    check) role=e23_expiry_reader ;;
    *) exit 2 ;;
esac
case "$2" in ''|*[!a-zA-Z0-9_]*) exit 2 ;; esac
: "${CREDENTIALS_DIRECTORY:?systemd credentials required}"
[ -s "$CREDENTIALS_DIRECTORY/pg_service.conf" ] && [ -f "$CREDENTIALS_DIRECTORY/pgpass" ] || exit 2
: "${RUNTIME_DIRECTORY:?private systemd runtime directory required}"
umask 077
passfile=$(mktemp "$RUNTIME_DIRECTORY/pgpass.XXXXXXXX")
trap 'rm -f -- "$passfile"' EXIT
trap 'exit 1' HUP INT TERM
cat -- "$CREDENTIALS_DIRECTORY/pgpass" > "$passfile"
if ! result=$(
    env -i PATH=/usr/bin:/bin PGSERVICEFILE="$CREDENTIALS_DIRECTORY/pg_service.conf" \
        PGPASSFILE="$passfile" PGCONNECT_TIMEOUT=5 \
        /usr/bin/psql -X -Atq -w --dbname="service=$role" -v ON_ERROR_STOP=1 \
        -v expected_database="$2" -v expected_user="$role" -f "$(dirname -- "$0")/$1.sql" 2>/dev/null
); then
    printf 'E23 %s failed; verify target, role and expiry watermark\n' "$1" >&2
    exit 1
fi
[ "$result" = 1 ] || exit 1
printf 'E23 %s succeeded\n' "$1"
