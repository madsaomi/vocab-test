from pathlib import Path

from django.db import migrations

SQL = (Path(__file__).resolve().parents[3] / "database" / "sql" / "0002_claims_only.sql").read_text(encoding="utf-8")


class Migration(migrations.Migration):
    """auth.uid() and friends trust only request.jwt.claims (security review, stage 4)."""

    dependencies = [("student_port", "0003_progress_overview")]
    operations = [migrations.RunSQL(SQL)]
