from pathlib import Path

from django.db import migrations

# database/ root (the directory that contains sql/).
BASE_DIR = Path(__file__).resolve().parents[3] / "database"


def _read(name):
    return (BASE_DIR / "sql" / name).read_text(encoding="utf-8-sig")


class Migration(migrations.Migration):
    """Apply database/sql/0001_progress_overview.sql on top of the legacy schema."""

    dependencies = [
        ("student_port", "0002_legacy_schema"),
    ]

    operations = [
        migrations.RunSQL(
            _read("0001_progress_overview.sql"),
            reverse_sql="drop function if exists public.my_progress_overview();",
        ),
    ]
