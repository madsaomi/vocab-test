create table public.assignment_followup_rounds (
  assignment_id uuid not null references public.assignment_checks(assignment_id),
  round_number integer not null check (round_number > 0),
  phase text not null check (phase in ('correction', 'retake_ready', 'retake', 'finished')),
  current_question integer not null default 1 check (current_question > 0),
  started_at timestamptz not null default now(),
  finished_at timestamptz,
  correct_count integer,
  primary key (assignment_id, round_number),
  check (
    (phase = 'finished' and finished_at is not null and correct_count is not null and correct_count >= 0)
    or (phase <> 'finished' and finished_at is null and correct_count is null)
  )
);

create table public.assignment_followup_questions (
  assignment_id uuid not null,
  round_number integer not null,
  kind text not null check (kind in ('correction', 'retake')),
  question integer not null check (question > 0),
  item_position integer not null,
  raw_answer text,
  normalized_answer text,
  verdict text check (verdict in ('correct', 'spelling', 'incorrect')),
  grading_reason text,
  answered_at timestamptz,
  pronunciation_status text check (pronunciation_status = 'unavailable'),
  pronunciation_reason text,
  pronunciation_recorded_at timestamptz,
  primary key (assignment_id, round_number, kind, question),
  unique (assignment_id, round_number, kind, item_position),
  foreign key (assignment_id, round_number)
    references public.assignment_followup_rounds(assignment_id, round_number),
  foreign key (assignment_id, item_position)
    references public.assignment_items(assignment_id, position)
);

alter table public.assignment_followup_rounds enable row level security;
alter table public.assignment_followup_questions enable row level security;
revoke all on public.assignment_followup_rounds, public.assignment_followup_questions
  from public, anon, authenticated;

-- Both first-check questions and completed retake questions are immutable.
-- Corrections use their own rows and never supply an independent score.
create function private.assignment_independent_answers(target uuid, attempt_round integer)
returns table (question integer, item_position integer, raw_answer text, verdict text)
language sql stable set search_path = ''
as $$
  select q.question, q.item_position, q.raw_answer, q.verdict
  from public.assignment_check_questions q
  where attempt_round = 0 and q.assignment_id = target
  union all
  select q.question, q.item_position, q.raw_answer, q.verdict
  from public.assignment_followup_questions q
  where attempt_round > 0 and q.assignment_id = target
    and q.round_number = attempt_round and q.kind = 'retake'
$$;

-- Include up to two correctly recalled words per miss when the assignment contains them.
create function private.assignment_correction_order(target uuid, previous_round integer)
returns table (question integer, item_position integer)
language sql volatile set search_path = ''
as $$
  with answers as (
    select a.item_position, a.verdict in ('incorrect', 'spelling') as needs_practice
    from private.assignment_independent_answers(target, previous_round) a
  ), shuffled as (
    select a.*,
      row_number() over (partition by a.needs_practice order by random()) as position_in_category,
      count(*) filter (where a.needs_practice) over () as weak_count
    from answers a
  )
  select row_number() over (order by case when s.needs_practice
    then 3 * s.position_in_category
    else s.position_in_category + (s.position_in_category - 1) / 2
  end)::integer, s.item_position
  from shuffled s
  where s.needs_practice or s.position_in_category <= 2 * s.weak_count
$$;

create function public.read_assignment_followup(target uuid) returns jsonb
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
  where a.id = target and a.student_id = auth.uid() and c.finished_at is not null;
  if not found then raise insufficient_privilege; end if;

  select * into latest from public.assignment_followup_rounds r
    where r.assignment_id = target order by r.round_number desc limit 1;
  if latest.phase = 'retake_ready' then
    return jsonb_build_object('phase', 'retake_ready', 'round', latest.round_number);
  end if;
  if latest.phase in ('correction', 'retake') then
    select count(*) into total from public.assignment_followup_questions q
    where q.assignment_id = target and q.round_number = latest.round_number and q.kind = latest.phase;
    select q.*, v.content into item
    from public.assignment_followup_questions q
    join public.assignment_items i on i.assignment_id = q.assignment_id and i.position = q.item_position
    join public.word_versions v on v.id = i.word_version_id
    where q.assignment_id = target and q.round_number = latest.round_number and q.kind = latest.phase
      and q.question = latest.current_question;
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
    into total, first_correct from private.assignment_independent_answers(target, 0) a;
  required := (4 * total + 4) / 5;
  select coalesce(jsonb_agg(jsonb_build_object('expected', v.content->>'word',
    'prompt', v.content->>'translation', 'answer', a.raw_answer, 'verdict', a.verdict)
    order by a.question), '[]'::jsonb) into missed
  from private.assignment_independent_answers(target, last_round) a
  join public.assignment_items i on i.assignment_id = target and i.position = a.item_position
  join public.word_versions v on v.id = i.word_version_id
  where a.verdict in ('incorrect', 'spelling');

  return jsonb_build_object('phase', 'result', 'first_correct', first_correct,
    'correct', coalesce(latest.correct_count, first_correct), 'total', total, 'required', required,
    'passed', coalesce(latest.correct_count, first_correct) >= required, 'attempts', last_round + 1,
    'pause', last_round > 0 and last_round % 2 = 0 and assignment.completed_at is null,
    'next_round', last_round + 1, 'missed', missed);
end
$$;

create function public.advance_assignment_followup(target uuid, round_number integer, question integer,
  step text, written text default null)
returns void language plpgsql security definer set search_path = ''
as $$
declare
  assignment public.assignments%rowtype;
  latest public.assignment_followup_rounds%rowtype;
  item public.assignment_followup_questions%rowtype;
  last_round integer;
  needs_break boolean;
  study_order integer[];
  test_order integer[];
  answer_normalized text;
  total integer;
  correct integer;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;
  select a.* into assignment
  from public.assignments a join public.assignment_checks c on c.assignment_id = a.id
  where a.id = target and a.student_id = auth.uid() and c.finished_at is not null
  for update of a;
  if not found then raise insufficient_privilege; end if;
  if step is null or step not in ('start_correction', 'resume_after_break', 'correction_write',
    'correction_next', 'start_retake', 'write', 'unavailable', 'next') then
    raise invalid_parameter_value;
  end if;
  if assignment.completed_at is not null then return; end if;

  select * into latest from public.assignment_followup_rounds r
    where r.assignment_id = target order by r.round_number desc limit 1;
  last_round := coalesce(latest.round_number, 0);

  if step in ('start_correction', 'resume_after_break') then
    needs_break := last_round > 0 and last_round % 2 = 0;
    if (latest.phase is not null and latest.phase <> 'finished')
      or round_number is distinct from last_round + 1 or question is distinct from 0
      or needs_break <> (step = 'resume_after_break') then return; end if;
    select count(*), count(*) filter (where a.verdict in ('correct', 'spelling'))
      into total, correct from private.assignment_independent_answers(target, last_round) a;
    if correct >= (4 * total + 4) / 5 then return; end if;
    insert into public.assignment_followup_rounds(assignment_id, round_number, phase)
      values (target, last_round + 1, 'correction');
    insert into public.assignment_followup_questions(assignment_id, round_number, kind, question, item_position)
      select target, last_round + 1, 'correction', ordered.question, ordered.item_position
      from private.assignment_correction_order(target, last_round) ordered;
    return;
  end if;

  if latest.round_number is null or round_number is distinct from latest.round_number then return; end if;
  if step = 'start_retake' and latest.phase = 'retake_ready' and question = 0 then
    select array_agg(position order by position), array_agg(position order by random())
      into study_order, test_order from public.assignment_items where assignment_id = target;
    if cardinality(test_order) > 1 and test_order = study_order then
      test_order := test_order[2:cardinality(test_order)] || test_order[1];
    end if;
    insert into public.assignment_followup_questions(assignment_id, round_number, kind, question, item_position)
      select target, last_round, 'retake', ordered.ordinality, ordered.position
      from unnest(test_order) with ordinality as ordered(position, ordinality);
    update public.assignment_followup_rounds r set phase = 'retake', current_question = 1
      where r.assignment_id = target and r.round_number = last_round;
    return;
  end if;

  if latest.phase not in ('correction', 'retake')
    or question is distinct from latest.current_question then return; end if;
  select * into item from public.assignment_followup_questions q
  where q.assignment_id = target and q.round_number = last_round
    and q.kind = latest.phase and q.question = latest.current_question;

  if item.answered_at is null and (
    (latest.phase = 'correction' and step = 'correction_write') or (latest.phase = 'retake' and step = 'write')
  ) then
    if written is null or length(written) > 250 then raise invalid_parameter_value; end if;
    answer_normalized := lower(regexp_replace(normalize(written), '^[[:space:]]+|[[:space:]]+$', '', 'g'));
    update public.assignment_followup_questions q
    set raw_answer = written, normalized_answer = answer_normalized,
      verdict = grade.verdict, grading_reason = grade.reason, answered_at = now()
    from public.assignment_items i
    cross join lateral private.grade_assignment_answer(i.word_version_id, answer_normalized) grade
    where i.assignment_id = q.assignment_id and i.position = q.item_position
      and q.assignment_id = target and q.round_number = last_round
      and q.kind = latest.phase and q.question = latest.current_question;
  elsif latest.phase = 'retake' and step = 'unavailable'
    and item.answered_at is not null and item.pronunciation_status is null then
    update public.assignment_followup_questions q
    set pronunciation_status = 'unavailable', pronunciation_reason = 'provider_not_configured',
      pronunciation_recorded_at = now()
    where q.assignment_id = target and q.round_number = last_round
      and q.kind = 'retake' and q.question = latest.current_question;
  elsif (latest.phase = 'correction' and step = 'correction_next' and item.answered_at is not null)
    or (latest.phase = 'retake' and step = 'next' and item.pronunciation_status is not null) then
    if exists (
      select 1 from public.assignment_followup_questions q
      where q.assignment_id = target and q.round_number = last_round
        and q.kind = latest.phase and q.question = latest.current_question + 1
    ) then
      update public.assignment_followup_rounds r set current_question = r.current_question + 1
        where r.assignment_id = target and r.round_number = last_round;
    elsif latest.phase = 'correction' then
      update public.assignment_followup_rounds r set phase = 'retake_ready'
        where r.assignment_id = target and r.round_number = last_round;
    else
      select count(*), count(*) filter (where a.verdict in ('correct', 'spelling'))
        into total, correct from private.assignment_independent_answers(target, last_round) a;
      update public.assignment_followup_rounds r set phase = 'finished', finished_at = now(), correct_count = correct
        where r.assignment_id = target and r.round_number = last_round;
      if correct >= (4 * total + 4) / 5 then
        update public.assignments set completed_at = now() where id = target and completed_at is null;
      end if;
    end if;
  end if;
end
$$;

revoke all on function private.assignment_independent_answers(uuid, integer),
  private.assignment_correction_order(uuid, integer) from public, anon, authenticated;
revoke all on function public.read_assignment_followup(uuid),
  public.advance_assignment_followup(uuid, integer, integer, text, text) from public, anon, authenticated;
grant execute on function public.read_assignment_followup(uuid),
  public.advance_assignment_followup(uuid, integer, integer, text, text) to authenticated;

-- The legacy result contains answer keys, so always redirect it once the learner
-- begins follow-up. Keep the original first-check implementation and contract.
alter function public.read_assignment_check(uuid) set schema private;
revoke all on function private.read_assignment_check(uuid) from public, anon, authenticated;

create function public.read_assignment_check(target uuid) returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
begin
  if not private.has_role('student') or not exists (
    select 1 from public.assignments a where a.id = target and a.student_id = auth.uid()
  ) then raise insufficient_privilege; end if;
  if exists (
    select 1 from public.assignment_followup_rounds r where r.assignment_id = target
  ) then
    return jsonb_build_object('phase', 'followup_active');
  end if;
  return private.read_assignment_check(target);
end
$$;
revoke all on function public.read_assignment_check(uuid) from public, anon, authenticated;
grant execute on function public.read_assignment_check(uuid) to authenticated;

create or replace function public.my_assignment_study(target uuid) returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare assignment public.assignments%rowtype;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;

  select a.* into assignment
  from public.assignments a
  where a.id = target and a.student_id = auth.uid()
    and a.assigned_on <= (now() at time zone 'Asia/Tashkent')::date
  for share;
  if not found then return null; end if;

  if exists (
    select 1 from public.assignment_checks c
    where c.assignment_id = target and c.finished_at is null
  ) or exists (
    select 1 from public.assignment_followup_rounds r
    where r.assignment_id = target and r.phase = 'retake'
  ) then
    raise object_not_in_prerequisite_state using message = 'Assessment is in progress';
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
        where i.assignment_id = target
      )
    )
    from public.groups g where g.id = assignment.group_id
  );
end
$$;

create or replace function public.my_daily_work() returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare today date := (now() at time zone 'Asia/Tashkent')::date;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;
  perform private.issue_assignments(auth.uid(), today);
  return jsonb_build_object('today', today, 'assignments', coalesce((
    select jsonb_agg(jsonb_build_object(
      'id', a.id,
      'date', a.assigned_on,
      'day', a.study_day,
      'deadline', a.deadline_at,
      'group', g.name,
      'word_count', (select count(*) from public.assignment_items i where i.assignment_id = a.id),
      'assessment_started', (c.assignment_id is not null and c.finished_at is null)
        or coalesce(followup.phase = 'retake', false),
      'assessment_finished', c.finished_at is not null,
      'followup_state', case
        when followup.phase = 'correction' then 'correction'
        when followup.phase in ('retake_ready', 'retake') then 'retake'
        when followup.phase = 'finished' and followup.round_number % 2 = 0 then 'pause'
        when followup.phase = 'finished' then 'result'
      end
    ) order by a.assigned_on desc, g.name)
    from public.assignments a
    join public.groups g on g.id = a.group_id
    left join public.assignment_checks c on c.assignment_id = a.id
    left join lateral (
      select r.phase, r.round_number from public.assignment_followup_rounds r
      where r.assignment_id = a.id order by r.round_number desc limit 1
    ) followup on true
    where a.student_id = auth.uid() and a.completed_at is null and a.assigned_on <= today
  ), '[]'::jsonb));
end
$$;
