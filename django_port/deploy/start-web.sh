#!/bin/sh
set -eu

: "${OWNER_DATABASE_URL:?Set OWNER_DATABASE_URL}"
: "${DATABASE_URL:?Set DATABASE_URL}"
: "${APP_DB_PASSWORD:?Set APP_DB_PASSWORD}"
: "${PORT:?Set PORT}"

# Prints the percent-decoded user or password of a postgres URL (user = $1, password = $2 selects).
# Same split as urllib: the authority ends at the first / ? #, the userinfo at the last @.
url_credential() {
    printf '%s' "$2" | LC_ALL=C awk -v want="$1" '
        function hexval(c) { return index("0123456789abcdef", tolower(c)) - 1 }
        function decode(text,    out, i, c) {
            out = ""
            for (i = 1; i <= length(text); i++) {
                c = substr(text, i, 1)
                if (c == "%" && hexval(substr(text, i + 1, 1)) >= 0 && hexval(substr(text, i + 2, 1)) >= 0) {
                    out = out sprintf("%c", hexval(substr(text, i + 1, 1)) * 16 + hexval(substr(text, i + 2, 1)))
                    i += 2
                } else {
                    out = out c
                }
            }
            return out
        }
        {
            gsub(/^[ \t\r\n]+|[ \t\r\n]+$/, "")
            sub(/^[A-Za-z][A-Za-z0-9+.-]*:\/\//, "")
            sub(/[\/?#].*$/, "")
            at = 0
            for (i = length($0); i >= 1; i--) if (substr($0, i, 1) == "@") { at = i; break }
            info = at ? substr($0, 1, at - 1) : ""
            colon = index(info, ":")
            if (want == "user") printf "%s", decode(colon ? substr(info, 1, colon - 1) : info)
            else printf "%s", decode(colon ? substr(info, colon + 1) : "")
        }'
}

# Refuse a miswired web role before touching the database; messages never contain secret values.
owner_user=$(url_credential user "$OWNER_DATABASE_URL")
app_user=$(url_credential user "$DATABASE_URL")
app_password=$(url_credential password "$DATABASE_URL")
if [ "$app_user" = "$owner_user" ]; then
    echo "DATABASE_URL must be the vocab_app role, not the OWNER_DATABASE_URL user." >&2
    exit 1
fi
if [ "$app_user" != "vocab_app" ]; then
    echo "DATABASE_URL must connect as the vocab_app role." >&2
    exit 1
fi
if [ "$app_password" != "$APP_DB_PASSWORD" ]; then
    echo "The DATABASE_URL password must equal APP_DB_PASSWORD." >&2
    exit 1
fi

cd /app
(
    # APP_DATABASE_URL makes provision_db_roles verify, after provisioning, a real connection
    # with the web URL (session_user vocab_app, not superuser, no bypassrls).
    export APP_DATABASE_URL="$DATABASE_URL"
    export DATABASE_URL="$OWNER_DATABASE_URL"
    python manage.py migrate --noinput
    python manage.py provision_db_roles
    python manage.py sync_app_secrets
)

unset OWNER_DATABASE_URL APP_DB_PASSWORD
# The web service is reachable only through the Railway edge, so X-Forwarded-* is trusted from any
# peer (the peer is always the proxy); without this every client shares the proxy's address.
exec uvicorn student_port.asgi:application \
    --host 0.0.0.0 \
    --port "$PORT" \
    --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-*}" \
    --workers "${WEB_CONCURRENCY:-2}" \
    --no-access-log
