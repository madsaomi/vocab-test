create table public.review_sessions (
  id uuid primary key default gen_random_uuid(),
  student_id uuid not null references public.profiles(id),
  started_at timestamptz not null default now(),
  current_question integer not null default 1 check (current_question > 0),
  finished_at timestamptz
);

create unique index review_sessions_one_active_per_student
  on public.review_sessions (student_id) where finished_at is null;

create table public.review_session_questions (
  session_id uuid not null references public.review_sessions(id),
  question integer not null check (question > 0),
  word_version_id uuid not null references public.word_versions(id),
  presented_at timestamptz,
  raw_answer text,
  normalized_answer text,
  verdict text check (verdict in ('correct', 'spelling', 'incorrect')),
  grading_reason text,
  answered_at timestamptz,
  response_ms integer check (response_ms >= 0),
  pronunciation_status text check (pronunciation_status = 'unavailable'),
  pronunciation_reason text,
  pronunciation_recorded_at timestamptz,
  primary key (session_id, question),
  unique (session_id, word_version_id)
);

alter table public.review_sessions enable row level security;
alter table public.review_session_questions enable row level security;
revoke all on public.review_sessions, public.review_session_questions from public, anon, authenticated;

create function public.start_review_session() returns uuid
language plpgsql security definer set search_path = ''
as $$
declare
  learner uuid := auth.uid();
  cutoff timestamptz;
  start_of_day timestamptz;
  target uuid;
  selected_versions uuid[];
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;

  -- Serialize selection for this learner before inspecting the active session.
  perform pg_advisory_xact_lock(660006, hashtext(learner::text));
  select id into target from public.review_sessions s
    where s.student_id = learner and s.finished_at is null;
  if found then return target; end if;

  cutoff := clock_timestamp();
  start_of_day := date_trunc('day', cutoff at time zone 'Asia/Tashkent') at time zone 'Asia/Tashkent';
  with eligible as materialized (
    select w.word_version_id, lower(btrim(v.content->>'translation')) as prompt_key,
      w.next_due_at < start_of_day as overdue, w.weak,
      date_trunc('hour', w.next_due_at) as due_hour, random() as shuffle_key
    from public.learner_word_state w
    join public.word_versions v on v.id = w.word_version_id
    where w.student_id = learner and w.next_due_at <= cutoff
  ), best_per_prompt as (
    select distinct on (prompt_key) *
    from eligible
    order by prompt_key, overdue desc, weak desc, due_hour, shuffle_key
  ), selected as (
    select * from best_per_prompt
    order by overdue desc, weak desc, due_hour, shuffle_key
    limit (select s.session_limit from public.review_settings s where s.id)
  )
  select array_agg(word_version_id order by overdue desc, weak desc, due_hour, shuffle_key)
    into selected_versions from selected;
  if selected_versions is null then return null; end if;

  insert into public.review_sessions(student_id, started_at) values (learner, cutoff) returning id into target;
  insert into public.review_session_questions(session_id, question, word_version_id, presented_at)
    select target, q.ordinality, q.word_version_id, case when q.ordinality = 1 then cutoff end
    from unnest(selected_versions) with ordinality q(word_version_id, ordinality);
  return target;
end
$$;

create function public.read_review_session(target uuid) returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
declare
  review public.review_sessions%rowtype;
  item record;
  total integer;
  correct integer;
  progress jsonb;
  missed jsonb;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;
  select * into review from public.review_sessions s
    where s.id = target and s.student_id = auth.uid();
  if not found then raise insufficient_privilege; end if;

  select count(*), count(*) filter (where q.verdict in ('correct', 'spelling')) into total, correct
  from public.review_session_questions q where q.session_id = target;
  if review.finished_at is not null then
    select coalesce(jsonb_agg(jsonb_build_object(
      'expected', v.content->>'word', 'prompt', v.content->>'translation',
      'answer', q.raw_answer, 'verdict', q.verdict
    ) order by q.question), '[]'::jsonb) into missed
    from public.review_session_questions q
    join public.word_versions v on v.id = q.word_version_id
    where q.session_id = target and q.verdict in ('incorrect', 'spelling');
    return jsonb_build_object('id', target, 'phase', 'result', 'correct', correct, 'total', total, 'missed', missed);
  end if;

  select q.*, v.content into item
  from public.review_session_questions q
  join public.word_versions v on v.id = q.word_version_id
  where q.session_id = target and q.question = review.current_question;
  progress := jsonb_build_object('id', target, 'question', item.question, 'total', total,
    'prompt', item.content->>'translation',
    'context', nullif(concat_ws(' · ', nullif(btrim(item.content->>'unit'), ''),
      nullif(btrim(item.content->>'part_of_speech'), '')), ''));
  if item.answered_at is null then
    return progress || jsonb_build_object('phase', 'question');
  end if;
  if item.pronunciation_status is null then
    return progress || jsonb_build_object('phase', 'pronunciation', 'answer', item.raw_answer);
  end if;
  return progress || jsonb_build_object('phase', 'feedback',
    'answer', item.raw_answer, 'expected', item.content->>'word', 'audio', item.content->>'audio',
    'verdict', item.verdict, 'pronunciation', item.pronunciation_status);
end
$$;

create function public.advance_review_session(target uuid, question integer, step text, written text default null)
returns void language plpgsql security definer set search_path = ''
as $$
declare
  review public.review_sessions%rowtype;
  item public.review_session_questions%rowtype;
  answer_normalized text;
  received_at timestamptz;
  response_time integer;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;
  select * into review from public.review_sessions s
    where s.id = target and s.student_id = auth.uid() for update;
  if not found then raise insufficient_privilege; end if;
  if step is null or step not in ('write', 'unavailable', 'next') then raise invalid_parameter_value; end if;
  if review.finished_at is not null or question is distinct from review.current_question then return; end if;

  select * into item from public.review_session_questions q
    where q.session_id = target and q.question = review.current_question;
  if step = 'write' and item.answered_at is null then
    if written is null or length(written) > 250 then raise invalid_parameter_value; end if;
    received_at := clock_timestamp();
    response_time := least(2147483647, greatest(0,
      floor(1000 * extract(epoch from received_at - item.presented_at))))::integer;
    answer_normalized := lower(regexp_replace(normalize(written), '^[[:space:]]+|[[:space:]]+$', '', 'g'));
    update public.review_session_questions q
    set raw_answer = written, normalized_answer = answer_normalized, verdict = grade.verdict,
      grading_reason = grade.reason, answered_at = received_at, response_ms = response_time
    from private.grade_assignment_answer(item.word_version_id, answer_normalized) grade
    where q.session_id = target and q.question = review.current_question;
  elsif step = 'unavailable' and item.answered_at is not null and item.pronunciation_status is null then
    received_at := clock_timestamp();
    perform private.apply_review_outcome(review.student_id, item.word_version_id, 'review',
      target::text || '/' || item.question, received_at, item.verdict, 'unavailable', item.response_ms);
    update public.review_session_questions q
    set pronunciation_status = 'unavailable', pronunciation_reason = 'provider_not_configured',
      pronunciation_recorded_at = received_at
    where q.session_id = target and q.question = review.current_question;
  elsif step = 'next' and item.pronunciation_status is not null then
    update public.review_session_questions q set presented_at = clock_timestamp()
      where q.session_id = target and q.question = review.current_question + 1;
    if found then
      update public.review_sessions s set current_question = review.current_question + 1 where s.id = target;
    else
      update public.review_sessions s set finished_at = clock_timestamp() where s.id = target;
    end if;
  end if;
end
$$;

revoke all on function public.start_review_session(), public.read_review_session(uuid),
  public.advance_review_session(uuid, integer, text, text) from public, anon, authenticated;
grant execute on function public.start_review_session(), public.read_review_session(uuid),
  public.advance_review_session(uuid, integer, text, text) to authenticated;
