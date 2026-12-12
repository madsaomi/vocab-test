#!/bin/sh
set -eu

: "${DATABASE_URL:?Set DATABASE_URL}"

cd /app
exec python manage.py send_telegram_digest
