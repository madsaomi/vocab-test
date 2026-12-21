from importlib import import_module

from django.db import migrations

_OLD = import_module("apps.accounts.migrations.0013_manage_staff").Migration.operations[0].sql.replace(
    "create function private.manage_staff(", "create or replace function private.manage_staff(", 1)
_ROLES = "('teacher','manager')"
assert _OLD.count(_ROLES) == 2 and "create or replace" in _OLD


class Migration(migrations.Migration):
    """Administrators may create and manage other administrators; nobody can act on themselves."""

    dependencies = [("student_port", "0019_beginner_ru_kaa")]
    operations = [migrations.RunSQL(_OLD.replace(_ROLES, "('teacher','manager','admin')"), _OLD)]
