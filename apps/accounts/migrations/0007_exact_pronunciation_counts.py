import os
from pathlib import Path

from django.db import migrations

# 0002_legacy_schema applies the database/migrations files only once, so a database that already
# ran it needs this migration to pick up the exact pronunciation counts in the teacher reports. The SQL is a plain
# `create or replace function`, so it is also safe on a database that just ran 0002.
SQL_NAME = "20261211000200_exact_pronunciation_counts.sql"


def _sql() -> str:
    directory = os.environ.get("LEGACY_MIGRATIONS_DIR")
    if not directory:
        raise RuntimeError(
            "LEGACY_MIGRATIONS_DIR is not set. Set it to the read-only directory that "
            "contains database/migrations (in the container: /legacy/migrations)."
        )
    return (Path(directory) / SQL_NAME).read_text(encoding="utf-8-sig")


class Migration(migrations.Migration):
    dependencies = [("student_port", "0006_readable_parent_digest")]
    # Not reversible: the previous definition lives in 20261206001100_focus_telemetry.sql.
    operations = [migrations.RunSQL(_sql())]
