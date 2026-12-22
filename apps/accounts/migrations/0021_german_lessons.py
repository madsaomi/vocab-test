from importlib import import_module

from django.db import migrations

_OLD = import_module("apps.accounts.migrations.0019_beginner_ru_kaa").STUDY
# The study card shows plurals and verb forms; the level tells which language the lesson teaches.
STUDY = _OLD.replace(
    "'ipa', v.content->>'ipa'\n", "'ipa', v.content->>'ipa',\n          'forms', v.content->>'forms'\n"
).replace("      'group', g.name,\n", "      'group', g.name,\n      'level', g.level,\n")
assert "'forms'" in STUDY and "'level', g.level" in STUDY

_LEVEL = """
create function public.my_assignment_level(target uuid) returns text
language sql stable security definer set search_path = '' as $$
  select g.level from public.assignments a join public.groups g on g.id = a.group_id
  where a.id = my_assignment_level.target and a.student_id = auth.uid() and private.has_role('student')
$$;
revoke all on function public.my_assignment_level(uuid) from public, anon, authenticated, service_role;
grant execute on function public.my_assignment_level(uuid) to authenticated;
"""


class Migration(migrations.Migration):
    dependencies = [("student_port", "0020_staff_admin_role")]
    operations = [
        migrations.RunSQL(STUDY, _OLD),
        migrations.RunSQL(_LEVEL, "drop function public.my_assignment_level(uuid);"),
    ]
