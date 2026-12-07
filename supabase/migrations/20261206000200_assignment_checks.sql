create extension if not exists fuzzystrmatch with schema extensions;

create table public.approved_spelling_variants (
  sense_id uuid not null references public.word_senses(id),
  spelling text not null check (length(spelling) between 1 and 120 and spelling = lower(btrim(spelling))),
  primary key (sense_id, spelling)
);

create table public.assignment_checks (
  assignment_id uuid primary key references public.assignments(id),
  current_question integer not null default 1 check (current_question > 0),
  started_at timestamptz not null default now(),
  finished_at timestamptz
);

create table public.assignment_check_questions (
  assignment_id uuid not null references public.assignment_checks(assignment_id),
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
  primary key (assignment_id, question),
  unique (assignment_id, item_position),
  foreign key (assignment_id, item_position)
    references public.assignment_items(assignment_id, position)
);

alter table public.approved_spelling_variants enable row level security;
alter table public.assignment_checks enable row level security;
alter table public.assignment_check_questions enable row level security;
revoke all on public.approved_spelling_variants, public.assignment_checks,
  public.assignment_check_questions from public, anon, authenticated;

create function private.grade_assignment_answer(word_version uuid, submitted text)
returns table (verdict text, reason text)
language sql stable set search_path = ''
as $$
  select decision.verdict, case
    when decision.verdict <> 'incorrect' then decision.reason
    when submitted = '' then 'no_answer'
    else 'unrecognized_answer'
  end
  from public.word_versions v
  cross join lateral (
    select lower(btrim(v.content->>'word')) as expected
  ) word
  cross join lateral (
    select case
      when submitted = word.expected then 'exact'
      when exists (
        select 1 from jsonb_array_elements_text(coalesce(v.content->'alternative_answers', '[]'::jsonb)) a(value)
        where lower(btrim(a.value)) = submitted
      ) then 'accepted_alternative'
      when length(word.expected) >= 5 and length(submitted) between 4 and 121
        and extensions.levenshtein_less_equal(left(submitted, 121), left(word.expected, 120), 1) = 1
        and exists (
          select 1 from public.approved_spelling_variants a
          where a.sense_id = v.sense_id and a.spelling = submitted
        )
        and not exists (
          select 1 from public.word_versions known
          where lower(btrim(known.content->>'word')) = submitted
            or exists (
              select 1 from jsonb_array_elements_text(coalesce(known.content->'alternative_answers', '[]'::jsonb)) a(value)
              where lower(btrim(a.value)) = submitted
            )
        ) then 'approved_one_edit'
    end as reason
  ) grade
  cross join lateral (
    select case
      when grade.reason in ('exact', 'accepted_alternative') then 'correct'
      when grade.reason = 'approved_one_edit' then 'spelling'
      else 'incorrect'
    end as verdict, grade.reason
  ) decision
  where v.id = word_version
$$;
revoke all on function private.grade_assignment_answer(uuid, text) from public, anon, authenticated;

create function public.read_assignment_check(target uuid) returns jsonb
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
    select 1 from public.assignments a where a.id = target and a.student_id = auth.uid()
  ) then raise insufficient_privilege; end if;

  select * into check_session from public.assignment_checks c where c.assignment_id = target;
  if not found then
    return jsonb_build_object('phase', 'ready');
  end if;
  select count(*)::integer, count(*) filter (where verdict in ('correct', 'spelling'))::integer
    into total, correct from public.assignment_check_questions where assignment_id = target;
  required := (4 * total + 4) / 5;
  if check_session.finished_at is not null then
    select coalesce(jsonb_agg(jsonb_build_object('expected', v.content->>'word',
      'prompt', v.content->>'translation', 'answer', q.raw_answer, 'verdict', q.verdict)
      order by q.question), '[]'::jsonb) into missed
    from public.assignment_check_questions q
    join public.assignment_items i on i.assignment_id = q.assignment_id and i.position = q.item_position
    join public.word_versions v on v.id = i.word_version_id
    where q.assignment_id = target and q.verdict in ('incorrect', 'spelling');
    return jsonb_build_object('phase', 'result', 'correct', correct, 'total', total,
      'required', required, 'passed', correct >= required, 'missed', missed);
  end if;

  select q.*, v.content into item
  from public.assignment_check_questions q
  join public.assignment_items i on i.assignment_id = q.assignment_id and i.position = q.item_position
  join public.word_versions v on v.id = i.word_version_id
  where q.assignment_id = target and q.question = check_session.current_question;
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

create function public.advance_assignment_check(target uuid, question integer, step text, written text default null)
returns void language plpgsql security definer set search_path = ''
as $$
declare
  assignment public.assignments%rowtype;
  check_session public.assignment_checks%rowtype;
  current_item public.assignment_check_questions%rowtype;
  study_order integer[];
  test_order integer[];
  answer_normalized text;
  total integer;
  correct integer;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;
  select * into assignment from public.assignments a
    where a.id = target and a.student_id = auth.uid() for update;
  if not found then raise insufficient_privilege; end if;
  if step is null or step not in ('start', 'write', 'unavailable', 'next') then
    raise invalid_parameter_value;
  end if;
  select * into check_session from public.assignment_checks c where c.assignment_id = target;

  if step = 'start' then
    if check_session.assignment_id is not null or assignment.completed_at is not null then return; end if;
    select array_agg(position order by position), array_agg(position order by random())
      into study_order, test_order from public.assignment_items where assignment_id = target;
    if test_order is null then raise no_data_found; end if;
    if cardinality(test_order) > 1 and test_order = study_order then
      test_order := test_order[2:cardinality(test_order)] || test_order[1];
    end if;
    insert into public.assignment_checks(assignment_id) values (target);
    insert into public.assignment_check_questions(assignment_id, question, item_position)
    select target, ordinality, position from unnest(test_order) with ordinality as positions(position, ordinality);
    return;
  end if;

  if check_session.assignment_id is null or check_session.finished_at is not null
    or question is distinct from check_session.current_question then return; end if;
  select * into current_item from public.assignment_check_questions q
    where q.assignment_id = target and q.question = check_session.current_question;

  if step = 'write' and current_item.answered_at is null then
    if written is null or length(written) > 250 then raise invalid_parameter_value; end if;
    answer_normalized := lower(regexp_replace(normalize(written), '^[[:space:]]+|[[:space:]]+$', '', 'g'));
    update public.assignment_check_questions q
    set raw_answer = written, normalized_answer = answer_normalized,
      verdict = grade.verdict, grading_reason = grade.reason, answered_at = now()
    from public.assignment_items i
    cross join lateral private.grade_assignment_answer(i.word_version_id, answer_normalized) grade
    where i.assignment_id = q.assignment_id and i.position = q.item_position
      and q.assignment_id = target and q.question = check_session.current_question;
  elsif step = 'unavailable' and current_item.answered_at is not null and current_item.pronunciation_status is null then
    update public.assignment_check_questions q
    set pronunciation_status = 'unavailable', pronunciation_reason = 'provider_not_configured',
      pronunciation_recorded_at = now()
    where q.assignment_id = target and q.question = check_session.current_question;
  elsif step = 'next' and current_item.pronunciation_status is not null then
    if exists (
      select 1 from public.assignment_check_questions q
      where q.assignment_id = target and q.question = check_session.current_question + 1
    ) then
      update public.assignment_checks set current_question = current_question + 1 where assignment_id = target;
    else
      select count(*)::integer, count(*) filter (where verdict in ('correct', 'spelling'))::integer
        into total, correct from public.assignment_check_questions where assignment_id = target;
      update public.assignment_checks set finished_at = now() where assignment_id = target;
      if correct >= (4 * total + 4) / 5 then
        update public.assignments set completed_at = now() where id = target and completed_at is null;
      end if;
    end if;
  end if;
end
$$;

revoke all on function public.read_assignment_check(uuid),
  public.advance_assignment_check(uuid, integer, text, text) from public, anon, authenticated;
grant execute on function public.read_assignment_check(uuid),
  public.advance_assignment_check(uuid, integer, text, text) to authenticated;
