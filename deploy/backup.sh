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
manifest=$(mktemp)
trap 'rm -f -- "$archive" "$raw_dump" "$manifest"' EXIT
export PYTHONPATH="$(dirname "$0")/../services/backup-monitor${PYTHONPATH:+:$PYTHONPATH}"
trap 'exit 130' INT
trap 'exit 143' TERM

dump_database() {
    python - "$manifest" <<'PY'
import json
import os
import subprocess
import sys

import psycopg
from psycopg.conninfo import conninfo_to_dict
from integrity import SUMMARY_SQL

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

# Match the libpq defaults used by both clients and keep upload credentials
# out of pg_dump. This environment is private to the Python subprocess.
for name in variables.values():
    os.environ.pop(name, None)
os.environ.update({variables[key]: value for key, value in options.items()})
env = {k: v for k, v in os.environ.items() if not k.startswith("BACKUP_")}
try:
    # Keep the exporting transaction alive until pg_dump finishes importing it.
    with psycopg.connect() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        db.execute("SET LOCAL row_security = off")
        snapshot = db.execute("SELECT pg_export_snapshot()").fetchone()[0]
        summary = db.execute(SUMMARY_SQL).fetchone()[0]
        subprocess.run(["pg_dump", "-w", "-Fc", "--snapshot=" + snapshot], env=env, check=True)
        with open(sys.argv[1], "w") as file:
            json.dump(summary, file)
except psycopg.Error:
    raise SystemExit("Database snapshot capture failed.") from None
except subprocess.CalledProcessError:
    raise SystemExit("pg_dump failed.") from None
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

if ! gzip -nc <"$raw_dump" | python -c '
import json, sys
from integrity import add_manifest
with open(sys.argv[1]) as file:
    add_manifest(json.load(file), sys.stdin.buffer, sys.stdout.buffer)
' "$manifest" | openssl enc -aes-256-cbc -pbkdf2 \
    -salt -pass env:BACKUP_PASSPHRASE -out "$archive"; then
    printf '%s\n' 'Database backup encryption failed.' >&2
    exit 1
fi
rm -f -- "$raw_dump"

object_name="vocab-$(date -u +%Y%m%dT%H%M%SZ)-v1.${archive##*/}.dump.gz.enc"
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
