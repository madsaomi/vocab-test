from django.db import migrations


# Keep the prior function definitions for a reversible migration. Only the
# bounded issuance and displayed-prompt changes below differ from base 0012.

_ISSUER = """
create or replace function private.issue_assignments(learner uuid, through_day date) returns void
language plpgsql security definer set search_path = ''
as $$
declare g record;
begin
  for g in select gr.id,gr.level,gr.starts_on,min(e.enrolled_on) as first_enrollment
    from public.groups gr join public.enrollments e on e.group_id = gr.id and e.withdrawn_at is null
    where (issue_assignments.learner is null or e.student_id = issue_assignments.learner) and gr.starts_on <= issue_assignments.through_day and e.enrolled_on <= issue_assignments.through_day
    group by gr.id order by gr.id
  loop
    with calendar as materialized (
      select * from private.group_calendar(g.id, greatest(g.starts_on,g.first_enrollment),
        issue_assignments.through_day - greatest(g.starts_on,g.first_enrollment) + 1) where study_day is not null
    ), plans as materialized (
      select c.*, words.ids from calendar c cross join lateral (
        select array_agg(v.id order by v.content->>'word_key',v.content->>'sense_key') as ids
        from (
          select distinct on (sense_id) id,content from public.word_versions
          where created_at < c.deadline_at order by sense_id,version desc
        ) v where v.content->>'level' = g.level and (v.content->>'day')::integer = c.study_day
      ) words where words.ids is not null
    ), issued as (
      insert into public.assignments(student_id,group_id,assigned_on,study_day,deadline_at)
      select e.student_id,g.id,p.calendar_date,p.study_day,p.deadline_at from plans p
      join public.enrollments e on e.group_id = g.id and e.withdrawn_at is null and e.enrolled_on <= p.calendar_date
      join public.profiles s on s.id = e.student_id and s.active
      join public.user_roles r on r.user_id = s.id and r.role = 'student'
      where issue_assignments.learner is null or issue_assignments.learner = e.student_id
      order by e.student_id,p.calendar_date
      on conflict do nothing returning id,assigned_on
    )
    insert into public.assignment_items(assignment_id,position,word_version_id)
    select i.id,u.position,u.version_id from issued i join plans p on p.calendar_date=i.assigned_on
    cross join lateral unnest(p.ids) with ordinality u(version_id,position);
  end loop;
end
$$;
"""
_ISSUER_V2 = _ISSUER.replace(
    "  for g in select gr.id,gr.level,gr.starts_on,min(e.enrolled_on) as first_enrollment",
    """  for g in select gr.id,gr.level,gr.starts_on,
      case when gr.prompt_language_enabled then gr.prompt_language else 'ru' end as selected_language,
      min(e.enrolled_on) as first_enrollment""",
).replace(
    """      select c.*, words.ids from calendar c cross join lateral (
        select array_agg(v.id order by v.content->>'word_key',v.content->>'sense_key') as ids""",
    """      select c.*, words.ids,
        case when words.has_full_translation then g.selected_language else 'ru' end as prompt_language,
        g.selected_language <> 'ru' and not words.has_full_translation as prompt_language_fallback
      from calendar c cross join lateral (
        select array_agg(v.id order by v.content->>'word_key',v.content->>'sense_key') as ids,
          bool_and(t.word_version_id is not null) as has_full_translation""",
).replace(
    "        ) v where v.content->>'level' = g.level and (v.content->>'day')::integer = c.study_day",
    """        ) v left join public.word_version_translations t
          on t.word_version_id=v.id and t.language_code=g.selected_language
        where v.content->>'level' = g.level and (v.content->>'day')::integer = c.study_day""",
).replace(
    """      insert into public.assignments(student_id,group_id,assigned_on,study_day,deadline_at)
      select e.student_id,g.id,p.calendar_date,p.study_day,p.deadline_at from plans p""",
    """      insert into public.assignments(student_id,group_id,assigned_on,study_day,deadline_at,prompt_language_fallback)
      select e.student_id,g.id,p.calendar_date,p.study_day,p.deadline_at,p.prompt_language_fallback from plans p""",
).replace(
    """    insert into public.assignment_items(assignment_id,position,word_version_id)
    select i.id,u.position,u.version_id from issued i join plans p on p.calendar_date=i.assigned_on""",
    """    insert into public.assignment_items(assignment_id,position,word_version_id,prompt_language)
    select i.id,u.position,u.version_id,p.prompt_language from issued i join plans p on p.calendar_date=i.assigned_on""",
)

_STUDY = """
create or replace function public.my_assignment_study(target uuid) returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare assignment public.assignments%rowtype;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;

  select a.* into assignment
  from public.assignments a
  where a.id = my_assignment_study.target and a.student_id = auth.uid()
    and a.assigned_on <= (now() at time zone 'Asia/Tashkent')::date
  for share;
  if not found then return null; end if;

  if exists (
    select 1 from public.assignment_checks c
    where c.assignment_id = my_assignment_study.target and c.finished_at is null
  ) or exists (
    select 1 from public.assignment_followup_rounds r
    where r.assignment_id = my_assignment_study.target and r.phase = 'retake'
  ) then
    raise object_not_in_prerequisite_state using message = 'Assessment is in progress';
  end if;

  if exists (
    select 1 from public.assignment_items i
    join public.word_versions v on v.id = i.word_version_id
    join private.pending_assessment_senses(auth.uid()) p on p.sense_id = v.sense_id
    where i.assignment_id = my_assignment_study.target
  ) then
    raise object_not_in_prerequisite_state using message = 'Words are being assessed elsewhere';
  end if;

  return (
    select jsonb_build_object(
      'id', assignment.id,
      'date', assignment.assigned_on,
      'day', assignment.study_day,
      'group', g.name,
      'words', (
        select coalesce(jsonb_agg(jsonb_build_object(
          'position', i.position,
          'word', v.content->>'word',
          'translation', v.content->>'translation',
          'part_of_speech', v.content->>'part_of_speech',
          'definition', v.content->>'definition',
          'example_1', v.content->>'example_1',
          'example_2', v.content->>'example_2',
          'image', v.content->>'image',
          'audio', v.content->>'audio'
        ) order by i.position), '[]'::jsonb)
        from public.assignment_items i
        join public.word_versions v on v.id = i.word_version_id
        where i.assignment_id = my_assignment_study.target
      )
    )
    from public.groups g where g.id = assignment.group_id
  );
end
$$;
"""
_STUDY_V2 = _STUDY.replace(
    """      'group', g.name,
      'words', (""",
    """      'group', g.name,
      'prompt_language_fallback', assignment.prompt_language_fallback,
      'words', (""",
).replace(
    "          'translation', v.content->>'translation',",
    "          'translation', private.assigned_prompt(i.word_version_id,i.prompt_language),",
)

_CHECK = """
create or replace function private.read_assignment_check(target uuid) returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
declare
  check_session public.assignment_checks%rowtype;
  item record;
  total integer;
  correct integer;
  required integer;
  progress jsonb;
  missed jsonb;
begin
  if not private.has_role('student') or not exists (
    select 1 from public.assignments a where a.id = read_assignment_check.target and a.student_id = auth.uid()
  ) then raise insufficient_privilege; end if;

  select * into check_session from public.assignment_checks c where c.assignment_id = read_assignment_check.target;
  if not found then
    return jsonb_build_object('phase', 'ready');
  end if;
  select count(*)::integer, count(*) filter (where q.verdict in ('correct', 'spelling'))::integer
    into total, correct from public.assignment_check_questions q where q.assignment_id = read_assignment_check.target;
  required := (4 * total + 4) / 5;
  if check_session.finished_at is not null then
    select coalesce(jsonb_agg(jsonb_build_object('expected', v.content->>'word',
      'prompt', v.content->>'translation', 'answer', q.raw_answer, 'verdict', q.verdict)
      order by q.question), '[]'::jsonb) into missed
    from public.assignment_check_questions q
    join public.assignment_items i on i.assignment_id = q.assignment_id and i.position = q.item_position
    join public.word_versions v on v.id = i.word_version_id
    where q.assignment_id = read_assignment_check.target and q.verdict in ('incorrect', 'spelling')
      and not exists (select 1 from private.pending_assessment_senses(auth.uid()) p where p.sense_id = v.sense_id);
    return jsonb_build_object('phase', 'result', 'correct', correct, 'total', total,
      'required', required, 'passed', correct >= required, 'missed', missed);
  end if;

  select q.*, v.content into item
  from public.assignment_check_questions q
  join public.assignment_items i on i.assignment_id = q.assignment_id and i.position = q.item_position
  join public.word_versions v on v.id = i.word_version_id
  where q.assignment_id = read_assignment_check.target and q.question = check_session.current_question;
  progress := jsonb_build_object('question', item.question, 'total', total, 'prompt', item.content->>'translation');
  if item.answered_at is null then
    return progress || jsonb_build_object('phase', 'question');
  elsif item.pronunciation_status is null then
    return progress || jsonb_build_object('phase', 'pronunciation', 'answer', item.raw_answer);
  end if;
  return progress || jsonb_build_object('phase', 'feedback', 'answer', item.raw_answer,
    'expected', item.content->>'word', 'audio', item.content->>'audio', 'verdict', item.verdict,
    'pronunciation', item.pronunciation_status);
end
$$;
"""
_CHECK_V2 = _CHECK.replace(
    "      'prompt', v.content->>'translation', 'answer', q.raw_answer, 'verdict', q.verdict)",
    "      'prompt', private.assigned_prompt(i.word_version_id,i.prompt_language), 'answer', q.raw_answer, 'verdict', q.verdict)",
).replace(
    "  select q.*, v.content into item",
    "  select q.*, v.content, private.assigned_prompt(i.word_version_id,i.prompt_language) as prompt into item",
).replace(
    "  progress := jsonb_build_object('question', item.question, 'total', total, 'prompt', item.content->>'translation');",
    "  progress := jsonb_build_object('question', item.question, 'total', total, 'prompt', item.prompt);",
)

_FOLLOWUP = """
create or replace function public.read_assignment_followup(target uuid) returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
declare
  assignment public.assignments%rowtype;
  latest public.assignment_followup_rounds%rowtype;
  item record;
  last_round integer;
  total integer;
  first_correct integer;
  required integer;
  progress jsonb;
  missed jsonb;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;
  select a.* into assignment
  from public.assignments a join public.assignment_checks c on c.assignment_id = a.id
  where a.id = read_assignment_followup.target and a.student_id = auth.uid() and c.finished_at is not null;
  if not found then raise insufficient_privilege; end if;

  select * into latest from public.assignment_followup_rounds r
    where r.assignment_id = read_assignment_followup.target order by r.round_number desc limit 1;
  if latest.phase = 'retake_ready' then
    return jsonb_build_object('phase', 'retake_ready', 'round', latest.round_number);
  end if;
  if latest.phase in ('correction', 'retake') then
    select count(*) into total from public.assignment_followup_questions q
    where q.assignment_id = read_assignment_followup.target and q.round_number = latest.round_number
      and q.kind = latest.phase;
    select q.*, v.content into item
    from public.assignment_followup_questions q
    join public.assignment_items i on i.assignment_id = q.assignment_id and i.position = q.item_position
    join public.word_versions v on v.id = i.word_version_id
    where q.assignment_id = read_assignment_followup.target and q.round_number = latest.round_number
      and q.kind = latest.phase and q.question = latest.current_question;
    progress := jsonb_build_object('round', latest.round_number, 'question', item.question,
      'total', total, 'prompt', item.content->>'translation');
    if item.answered_at is null then
      return progress || jsonb_build_object('phase', case when latest.phase = 'correction'
        then 'correction_question' else 'question' end);
    end if;
    if latest.phase = 'retake' and item.pronunciation_status is null then
      return progress || jsonb_build_object('phase', 'pronunciation', 'answer', item.raw_answer);
    end if;
    return progress || jsonb_build_object('phase', case when latest.phase = 'correction'
        then 'correction_feedback' else 'feedback' end,
      'answer', item.raw_answer, 'expected', item.content->>'word', 'audio', item.content->>'audio',
      'verdict', item.verdict, 'pronunciation', item.pronunciation_status);
  end if;

  last_round := coalesce(latest.round_number, 0);
  select count(*), count(*) filter (where a.verdict in ('correct', 'spelling'))
    into total, first_correct from private.assignment_independent_answers(read_assignment_followup.target, 0) a;
  required := (4 * total + 4) / 5;
  select coalesce(jsonb_agg(jsonb_build_object('expected', v.content->>'word',
    'prompt', v.content->>'translation', 'answer', a.raw_answer, 'verdict', a.verdict)
    order by a.question), '[]'::jsonb) into missed
  from private.assignment_independent_answers(read_assignment_followup.target, last_round) a
  join public.assignment_items i on i.assignment_id = read_assignment_followup.target and i.position = a.item_position
  join public.word_versions v on v.id = i.word_version_id
  where a.verdict in ('incorrect', 'spelling')
    and not exists (select 1 from private.pending_assessment_senses(auth.uid()) p where p.sense_id = v.sense_id);

  return jsonb_build_object('phase', 'result', 'first_correct', first_correct,
    'correct', coalesce(latest.correct_count, first_correct), 'total', total, 'required', required,
    'passed', coalesce(latest.correct_count, first_correct) >= required, 'attempts', last_round + 1,
    'pause', last_round > 0 and last_round % 2 = 0 and assignment.completed_at is null,
    'next_round', last_round + 1, 'missed', missed);
end
$$;
"""
_FOLLOWUP_V2 = _FOLLOWUP.replace(
    "    select q.*, v.content into item",
    "    select q.*, v.content, private.assigned_prompt(i.word_version_id,i.prompt_language) as prompt into item",
).replace(
    "      'total', total, 'prompt', item.content->>'translation');",
    "      'total', total, 'prompt', item.prompt);",
).replace(
    "    'prompt', v.content->>'translation', 'answer', a.raw_answer, 'verdict', a.verdict)",
    "    'prompt', private.assigned_prompt(i.word_version_id,i.prompt_language), 'answer', a.raw_answer, 'verdict', a.verdict)",
)

_SETUP = """
alter table public.groups add column prompt_language_enabled boolean not null default false;
alter table public.assignments add column prompt_language_fallback boolean not null default false;

create function public.save_group_with_prompt_language(
    target uuid, creating boolean, group_name text, group_level text, start_date date,
    teacher uuid, manager uuid, students uuid[], language text
) returns void language plpgsql security definer set search_path = '' as $$
begin
  if not private.has_role('admin') then raise insufficient_privilege; end if;
  if language is not null and language not in ('ru','uz','kaa') then
    raise invalid_parameter_value;
  end if;
  perform public.save_group(target,creating,group_name,group_level,start_date,teacher,manager,students);
  if language is not null then
    update public.groups set prompt_language=language,prompt_language_enabled=true where id=target;
  end if;
end
$$;

create function public.group_prompt_fallback_count(target uuid) returns bigint
language plpgsql stable security definer set search_path = '' as $$
begin
  if not private.has_role('admin') then raise insufficient_privilege; end if;
  return (select count(*) from public.assignments a where a.group_id=target and a.prompt_language_fallback);
end
$$;

create function private.assigned_prompt(version_id uuid, language text) returns text
language sql stable set search_path = '' as $$
  select prompt from public.word_version_translations t
  where t.word_version_id=version_id and t.language_code=language
$$;

revoke all on function public.save_group_with_prompt_language(uuid,boolean,text,text,date,uuid,uuid,uuid[],text),
  public.group_prompt_fallback_count(uuid), private.assigned_prompt(uuid,text)
  from public, anon, authenticated, service_role;
grant execute on function public.save_group_with_prompt_language(uuid,boolean,text,text,date,uuid,uuid,uuid[],text),
  public.group_prompt_fallback_count(uuid) to authenticated;
"""
_CLEANUP = """
-- Keep the issued snapshots and saved language settings in their existing tables.
drop function public.save_group_with_prompt_language(uuid,boolean,text,text,date,uuid,uuid,uuid[],text);
drop function public.group_prompt_fallback_count(uuid);
drop function private.assigned_prompt(uuid,text);
alter table public.assignments drop column prompt_language_fallback;
alter table public.groups drop column prompt_language_enabled;
"""


class Migration(migrations.Migration):
    dependencies = [("student_port", "0015_review_queue_eligibility")]
    operations = [
        migrations.RunSQL(
            "\n".join((_SETUP, _ISSUER_V2, _STUDY_V2, _CHECK_V2, _FOLLOWUP_V2)),
            "\n".join((_ISSUER, _STUDY, _CHECK, _FOLLOWUP, _CLEANUP)),
        ),
    ]
