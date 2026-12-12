import os
from pathlib import Path

from django.db import migrations

# database/ root (the directory that contains compat/).
BASE_DIR = Path(__file__).resolve().parents[3] / "database"
COMPAT_DIR = BASE_DIR / "compat"

# pg_cron is optional. postgres:17-alpine does not ship it, so the raw statement in
# 20261206000100_assignments.sql would fail. We run it guarded instead: if pg_cron is
# present it is created, otherwise the no-op cron.schedule stub from compat/ is used.
PG_CRON_STMT = "create extension if not exists pg_cron;"
PG_CRON_GUARD = (
    "do $$ begin create extension if not exists pg_cron; "
    "exception when others then null; end $$;"
)


def _prepare(sql: str) -> str:
    return sql.replace(PG_CRON_STMT, PG_CRON_GUARD)


def _legacy_dir() -> Path:
    directory = os.environ.get("LEGACY_MIGRATIONS_DIR")
    if not directory:
        raise RuntimeError(
            "LEGACY_MIGRATIONS_DIR is not set. Set it to the read-only directory that "
            "contains database/migrations (in the container: /legacy/migrations)."
        )
    path = Path(directory)
    if not path.is_dir():
        raise RuntimeError(f"LEGACY_MIGRATIONS_DIR is not a directory: {directory!r}")
    return path


class Migration(migrations.Migration):
    """Apply compat/*.sql then every database/migrations/*.sql, by name, unchanged."""

    dependencies = [
        ("student_port", "0001_initial"),
    ]

    # Irreversible by design: the legacy schema is applied once and never torn down.
    # compat/*.sql are self-contained and idempotent; only the legacy migration files
    # need the pg_cron guard.
    operations = [
        migrations.RunSQL(path.read_text(encoding="utf-8-sig"))
        for path in sorted(COMPAT_DIR.glob("*.sql"))
    ] + [
        migrations.RunSQL(_prepare(path.read_text(encoding="utf-8-sig")))
        for path in sorted(_legacy_dir().glob("*.sql"))
    ]
