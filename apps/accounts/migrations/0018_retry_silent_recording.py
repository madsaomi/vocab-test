from pathlib import Path

from django.db import migrations

SQL = (
    Path(__file__).resolve().parents[3] / "database" / "sql" / "0005_retry_silent_recording.sql"
).read_text(encoding="utf-8")
REVERSE_SQL = (
    SQL.replace("position(unsure_line in", "position(silent_line in")
    .replace("definition, unsure_line, silent_line", "definition, silent_line, unsure_line")
)


class Migration(migrations.Migration):
    dependencies = [("student_port", "0017_retry_unsure_pronunciation")]
    operations = [migrations.RunSQL(SQL, reverse_sql=REVERSE_SQL)]
