from django.db import migrations

TABLES = ("assignment_check_questions", "assignment_followup_questions", "review_session_questions")

SETUP = "\n".join(f"""
alter table public.{table}
  add column attempts smallint not null default 0,
  add column first_answer text,
  add column last_wrong_answer text;""" for table in TABLES) + """
alter table public.assignments add column studied_at timestamptz;

-- A wrong answer reopens the question until the third try, in every kind of check. The first one is
-- kept, so reports still tell what the student knew at once. An empty answer ("не знаю") is final.
create function private.reopen_wrong_answer() returns trigger
language plpgsql set search_path = '' as $$
begin
  if old.answered_at is not null or new.answered_at is null or new.verdict is distinct from 'incorrect'
    or coalesce(new.normalized_answer, '') = '' or old.attempts >= 2
    or current_setting('app.single_attempt', true) = 'on' then
    return new;
  end if;
  -- Sending the same wrong word again (a double click) does not use up a try.
  if lower(btrim(new.raw_answer)) is distinct from lower(btrim(old.last_wrong_answer)) then
    new.attempts := old.attempts + 1;
  end if;
  new.first_answer := coalesce(old.first_answer, new.raw_answer);
  new.last_wrong_answer := new.raw_answer;
  new.raw_answer := null;
  new.normalized_answer := null;
  new.verdict := null;
  new.grading_reason := null;
  new.answered_at := null;
  if tg_table_name = 'review_session_questions' then new.response_ms := null; end if;
  return new;
end $$;
revoke all on function private.reopen_wrong_answer() from public, anon, authenticated, service_role;
""" + "\n".join(f"""
create trigger reopen_wrong_answer before update of answered_at on public.{table}
  for each row execute function private.reopen_wrong_answer();""" for table in TABLES) + """

create function public.finish_study(target uuid) returns void
language plpgsql security definer set search_path = '' as $$
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;
  update public.assignments a set studied_at = now()
    where a.id = finish_study.target and a.student_id = auth.uid() and a.studied_at is null
      and a.assigned_on <= (now() at time zone 'Asia/Tashkent')::date;
end $$;
create function public.my_assignment_studied_at(target uuid) returns timestamptz
language sql stable security definer set search_path = '' as $$
  select a.studied_at from public.assignments a
  where a.id = my_assignment_studied_at.target and a.student_id = auth.uid() and private.has_role('student')
$$;
revoke all on function public.finish_study(uuid), public.my_assignment_studied_at(uuid)
  from public, anon, authenticated, service_role;
grant execute on function public.finish_study(uuid), public.my_assignment_studied_at(uuid) to authenticated;
"""

CLEANUP = """
drop function public.finish_study(uuid);
drop function public.my_assignment_studied_at(uuid);
""" + "\n".join(f"""
drop trigger reopen_wrong_answer on public.{table};
alter table public.{table} drop column attempts, drop column first_answer, drop column last_wrong_answer;"""
                for table in TABLES) + """
drop function private.reopen_wrong_answer();
alter table public.assignments drop column studied_at;
"""

_TRIES = ", 'attempts', item.attempts, 'last_answer', item.last_wrong_answer)"
# (function, old text, new text): small edits of the functions as they stand in the database.
PATCHES = (
    ("private.read_assignment_check", "jsonb_build_object('phase', 'question')",
     "jsonb_build_object('phase', 'question'" + _TRIES),
    ("public.read_review_session", "jsonb_build_object('phase', 'question')",
     "jsonb_build_object('phase', 'question'" + _TRIES),
    ("public.read_assignment_followup", "then 'correction_question' else 'question' end)",
     "then 'correction_question' else 'question' end" + _TRIES),
    ("public.my_daily_work", "'deadline', a.deadline_at,", "'deadline', a.deadline_at, 'studied_at', a.studied_at,"),
    # The mobile API answers in one step and cannot ask again.
    ("public.submit_session_answer", "  normalized_step := case",
     "  perform set_config('app.single_attempt', 'on', true);\n  normalized_step := case"),
    # First-attempt accuracy counts only words that were right at once.
    ("private.teacher_report_assignments",
     "correct,\n      count(*)::integer as total\n    from private.assignment_independent_answers(a.id, 0) q",
     "correct,\n      count(*)::integer as total\n    from (select f.question, f.item_position,"
     " case when f.first_answer is null then f.verdict else 'incorrect' end as verdict"
     " from public.assignment_check_questions f where f.assignment_id = a.id) q"),
    ("public.teacher_student_report", "coalesce(first_answer.raw_answer,retake.raw_answer,review.raw_answer) as answer",
     "concat_ws(' → ', coalesce(first_answer.first_answer,retake.first_answer,review.first_answer),"
     " coalesce(first_answer.raw_answer,retake.raw_answer,review.raw_answer)) as answer"),
)


def _apply(schema_editor, patches):
    with schema_editor.connection.cursor() as cursor:
        for name, old, new in patches:
            cursor.execute("select pg_get_functiondef(%s::regproc)", [name])
            source = cursor.fetchone()[0].replace("\r\n", "\n")
            if source.count(old) != 1:
                raise RuntimeError(f"{name}: expected one match, found {source.count(old)}")
            cursor.execute(source.replace(old, new).replace("%", "%%"), [])


def forwards(apps, schema_editor):
    _apply(schema_editor, PATCHES)


def backwards(apps, schema_editor):
    _apply(schema_editor, [(name, new, old) for name, old, new in PATCHES])


class Migration(migrations.Migration):
    dependencies = [("student_port", "0021_german_lessons")]
    operations = [migrations.RunSQL(SETUP, CLEANUP), migrations.RunPython(forwards, backwards)]
