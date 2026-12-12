from django.db import migrations, models


def assign_student_logins(apps, schema_editor):
    Account = apps.get_model("student_port", "Account")
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("""
            select user_id from public.user_roles
            group by user_id having count(*) = 1 and bool_or(role = 'student')
            order by user_id
        """)
        student_ids = [row[0] for row in cursor]
    used = set()
    accounts = list(Account.objects.filter(pk__in=student_ids).order_by("pk"))
    for account in accounts:
        stem = f"s{account.pk.hex[:10]}"
        login = stem
        suffix = 2
        while login in used:
            login = f"{stem}-{suffix}"
            suffix += 1
        account.student_login = login
        used.add(login)
    Account.objects.bulk_update(accounts, ["student_login"], batch_size=500)


class Migration(migrations.Migration):
    dependencies = [("student_port", "0007_exact_pronunciation_counts")]
    operations = [
        migrations.AddField(
            model_name="account", name="student_login",
            field=models.CharField(max_length=24, unique=True, null=True, blank=True),
        ),
        migrations.RunPython(assign_student_logins, migrations.RunPython.noop),
    ]
