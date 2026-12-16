from pathlib import Path

from django.db import migrations

SQL = (
    Path(__file__).resolve().parents[3] / "database" / "sql" / "0004_retry_unsure_pronunciation.sql"
).read_text(encoding="utf-8")
REVERSE_SQL = (
    SQL.replace("position(final_line in", "position(retry_line in")
    .replace("definition, final_line, retry_line", "definition, retry_line, final_line")
)


class Migration(migrations.Migration):
    dependencies = [("student_port", "0016_group_prompt_language")]
    operations = [migrations.RunSQL(SQL, reverse_sql=REVERSE_SQL)]
