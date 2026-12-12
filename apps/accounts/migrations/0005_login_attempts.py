from pathlib import Path

from django.db import migrations

SQL = (Path(__file__).resolve().parents[3] / "database" / "sql" / "0003_login_attempts.sql").read_text(encoding="utf-8")
REVERSE_SQL = """
DROP FUNCTION private.login_blocked(text, integer, interval);
DROP FUNCTION private.register_login_failure(text);
DROP TABLE private.login_attempts;
"""


class Migration(migrations.Migration):
    dependencies = [("student_port", "0004_claims_only")]
    operations = [migrations.RunSQL(SQL, reverse_sql=REVERSE_SQL)]
