#!/bin/bash
set -euo pipefail
umask 077

: "${BACKUP_DATABASE_URL:?Set BACKUP_DATABASE_URL}"
: "${BACKUP_PASSPHRASE:?Set BACKUP_PASSPHRASE}"
: "${BACKUP_S3_ENDPOINT:?Set BACKUP_S3_ENDPOINT}"
: "${BACKUP_S3_BUCKET:?Set BACKUP_S3_BUCKET}"
: "${BACKUP_S3_REGION:?Set BACKUP_S3_REGION}"
: "${BACKUP_S3_ACCESS_KEY_ID:?Set BACKUP_S3_ACCESS_KEY_ID}"
: "${BACKUP_S3_SECRET_ACCESS_KEY:?Set BACKUP_S3_SECRET_ACCESS_KEY}"

archive=$(mktemp)
raw_dump=$(mktemp)
trap 'rm -f -- "$archive" "$raw_dump"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

dump_database() {
    python - <<'PY'
import os

from psycopg.conninfo import conninfo_to_dict

try:
    options = conninfo_to_dict(os.environ["BACKUP_DATABASE_URL"])
except Exception:
    # The driver message may quote part of the URL, which carries the password.
    raise SystemExit("BACKUP_DATABASE_URL is not a valid PostgreSQL connection URL.") from None
variables = {
    "host": "PGHOST",
    "hostaddr": "PGHOSTADDR",
    "port": "PGPORT",
    "user": "PGUSER",
    "dbname": "PGDATABASE",
    "password": "PGPASSWORD",
    "sslmode": "PGSSLMODE",
    "sslrootcert": "PGSSLROOTCERT",
    "sslcert": "PGSSLCERT",
    "sslkey": "PGSSLKEY",
    "connect_timeout": "PGCONNECT_TIMEOUT",
    "target_session_attrs": "PGTARGETSESSIONATTRS",
    "channel_binding": "PGCHANNELBINDING",
}
if options.keys() - variables.keys() or not options.get("dbname"):
    raise SystemExit("BACKUP_DATABASE_URL has an unsupported or missing connection parameter.")

env = os.environ.copy()
for name in variables.values():
    env.pop(name, None)
env.update({variables[key]: value for key, value in options.items()})
env.pop("BACKUP_DATABASE_URL", None)
env.pop("BACKUP_PASSPHRASE", None)
try:
    os.execvpe("pg_dump", ["pg_dump", "-w", "-Fc"], env)
except OSError:
    raise SystemExit("pg_dump could not be started.") from None
PY
}

# Diagnostics of pg_dump, gzip and openssl go to the log (stderr); none of them prints credentials.
if ! dump_database >"$raw_dump"; then
    printf '%s\n' 'Database backup creation failed.' >&2
    exit 1
fi

# A pg_dump -Fc archive always starts with the PGDMP magic; an empty or foreign output is not a backup.
min_dump_bytes=64
dump_bytes=$(wc -c <"$raw_dump")
if [ "$dump_bytes" -lt "$min_dump_bytes" ] || [ "$(head -c 5 "$raw_dump")" != "PGDMP" ]; then
    printf '%s\n' "Database backup creation failed: pg_dump output is empty, too small (${dump_bytes} bytes) or not a custom-format archive." >&2
    exit 1
fi

if ! gzip -c <"$raw_dump" | openssl enc -aes-256-cbc -pbkdf2 \
    -salt -pass env:BACKUP_PASSPHRASE -out "$archive"; then
    printf '%s\n' 'Database backup encryption failed.' >&2
    exit 1
fi
rm -f -- "$raw_dump"

object_name="vocab-$(date -u +%Y%m%dT%H%M%SZ)-${archive##*/}.dump.gz.enc"
target="${BACKUP_S3_ENDPOINT%/}/${BACKUP_S3_BUCKET}/${object_name}"
case $target in
    *[[:cntrl:]]*)
        printf '%s\n' 'Backup S3 endpoint, bucket or object name contains control characters.' >&2
        exit 1
        ;;
esac

curl_credentials() {
    python - <<'PY'
import os

def quote(value):
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise SystemExit(1)
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'

access_key = os.environ["BACKUP_S3_ACCESS_KEY_ID"]
secret_key = os.environ["BACKUP_S3_SECRET_ACCESS_KEY"]
print("user = " + quote(f"{access_key}:{secret_key}"))

session_token = os.environ.get("BACKUP_S3_SESSION_TOKEN")
if session_token:
    print("header = " + quote(f"x-amz-security-token: {session_token}"))
PY
}

if ! (
    curl_credentials | curl -q --config - \
        --silent --fail --output /dev/null --proto '=https' \
        --connect-timeout 15 --max-time 1800 --retry 3 \
        --aws-sigv4 "aws:amz:${BACKUP_S3_REGION}:s3" \
        --upload-file "$archive" --url "$target"
) 2>/dev/null; then
    printf '%s\n' 'Database backup upload failed.' >&2
    exit 1
fi

printf '%s\n' 'Encrypted database backup uploaded.'
