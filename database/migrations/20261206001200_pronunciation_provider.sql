alter table public.assignment_check_questions
  drop constraint if exists assignment_check_questions_pronunciation_status_check,
  add constraint assignment_check_questions_pronunciation_status_check
    check (pronunciation_status in ('correct', 'issue', 'unavailable'));

alter table public.assignment_followup_questions
  drop constraint if exists assignment_followup_questions_pronunciation_status_check,
  add constraint assignment_followup_questions_pronunciation_status_check
    check (pronunciation_status in ('correct', 'issue', 'unavailable'));

alter table public.review_session_questions
  drop constraint if exists review_session_questions_pronunciation_status_check,
  add constraint review_session_questions_pronunciation_status_check
    check (pronunciation_status in ('correct', 'issue', 'unavailable'));

create table public.pronunciation_results (
  id uuid primary key default gen_random_uuid(),
  student_id uuid not null references public.profiles(id),
  session_kind text not null check (session_kind in ('check', 'followup', 'review')),
  session_id uuid not null,
  round_number integer not null default 0 check (round_number >= 0),
  question integer not null check (question >= 1),
  attempt_number integer not null check (attempt_number between 1 and 4),
  status text not null check (status in ('correct', 'issue', 'unavailable')),
  confidence numeric(4,3) check (confidence is null or (confidence >= 0 and confidence <= 1)),
  reason text,
  provider text not null,
  model_version text not null,
  created_at timestamptz not null default now(),
  unique (student_id, session_kind, session_id, round_number, question, attempt_number)
);

create index pronunciation_results_session_idx
  on public.pronunciation_results(session_kind, session_id, round_number, question);

alter table public.pronunciation_results enable row level security;
revoke all on public.pronunciation_results from public, anon, authenticated;

create function private.lookup_pronunciation_question(
  learner uuid,
  p_session_kind text,
  p_session_id uuid,
  p_round_number integer,
  p_question integer
)
returns table (
  word text,
  audio text,
  word_version_id uuid,
  verdict text,
  response_ms integer
)
language plpgsql stable set search_path = ''
as $$
begin
  if p_session_kind = 'check' then
    return query
    select v.content->>'word', nullif(v.content->>'audio', ''), v.id, q.verdict, null::integer
    from public.assignments a
    join public.assignment_checks c on c.assignment_id = a.id
    join public.assignment_check_questions q on q.assignment_id = a.id
    join public.assignment_items i on i.assignment_id = a.id and i.position = q.item_position
    join public.word_versions v on v.id = i.word_version_id
    where a.id = p_session_id and a.student_id = learner
      and c.finished_at is null and c.current_question = p_question
      and q.question = p_question and p_round_number = 0
      and q.answered_at is not null and q.pronunciation_status is null;
  elsif p_session_kind = 'followup' then
    return query
    select v.content->>'word', nullif(v.content->>'audio', ''), v.id, q.verdict, null::integer
    from public.assignments a
    join public.assignment_followup_rounds r on r.assignment_id = a.id and r.round_number = p_round_number
    join public.assignment_followup_questions q on q.assignment_id = a.id
      and q.round_number = p_round_number and q.kind = 'retake'
    join public.assignment_items i on i.assignment_id = a.id and i.position = q.item_position
    join public.word_versions v on v.id = i.word_version_id
    where a.id = p_session_id and a.student_id = learner
      and r.phase = 'retake' and r.current_question = p_question
      and q.question = p_question
      and q.answered_at is not null and q.pronunciation_status is null;
  elsif p_session_kind = 'review' then
    return query
    select v.content->>'word', nullif(v.content->>'audio', ''), v.id, q.verdict, q.response_ms
    from public.review_sessions s
    join public.review_session_questions q on q.session_id = s.id
    join public.word_versions v on v.id = q.word_version_id
    where s.id = p_session_id and s.student_id = learner
      and s.finished_at is null and s.current_question = p_question
      and q.question = p_question and p_round_number = 0
      and q.answered_at is not null and q.pronunciation_status is null;
  end if;
end
$$;

create function public.pronunciation_question_context(
  session_kind text,
  session_id uuid,
  round_number integer,
  question integer
)
returns jsonb language plpgsql stable security definer set search_path = ''
as $$
declare
  learner uuid := auth.uid();
  qrow record;
  attempts_used integer;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;
  if session_kind is null or session_kind not in ('check', 'followup', 'review')
    or session_id is null
    or round_number is null or round_number < 0
    or question is null or question < 1 then
    raise invalid_parameter_value;
  end if;

  select * into qrow
  from private.lookup_pronunciation_question(learner, session_kind, session_id, round_number, question);
  if not found then raise insufficient_privilege; end if;

  select count(*)::integer into attempts_used
  from public.pronunciation_results r
  where r.student_id = learner and r.session_kind = pronunciation_question_context.session_kind
    and r.session_id = pronunciation_question_context.session_id
    and r.round_number = pronunciation_question_context.round_number
    and r.question = pronunciation_question_context.question;

  return jsonb_build_object(
    'word', qrow.word,
    'audio', qrow.audio,
    'attempts_used', attempts_used,
    'max_attempts', 4
  );
end
$$;

create function public.record_pronunciation_attempt(
  session_kind text,
  session_id uuid,
  round_number integer,
  question integer,
  status text,
  confidence numeric,
  reason text,
  provider text,
  model_version text
)
returns jsonb language plpgsql security definer set search_path = ''
as $$
declare
  learner uuid := auth.uid();
  qrow record;
  next_attempt integer;
  should_finalize boolean;
  final_reason text;
  received_at timestamptz;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;
  if session_kind is null or session_kind not in ('check', 'followup', 'review')
    or session_id is null
    or round_number is null or round_number < 0
    or question is null or question < 1
    or status is null or status not in ('correct', 'issue', 'unavailable')
    or (confidence is not null and (confidence < 0 or confidence > 1))
    or provider is null or length(trim(provider)) = 0
    or model_version is null or length(trim(model_version)) = 0 then
    raise invalid_parameter_value;
  end if;

  select * into qrow
  from private.lookup_pronunciation_question(learner, session_kind, session_id, round_number, question);
  if not found then raise insufficient_privilege; end if;

  select coalesce(max(r.attempt_number), 0)::integer + 1 into next_attempt
  from public.pronunciation_results r
  where r.student_id = learner and r.session_kind = record_pronunciation_attempt.session_kind
    and r.session_id = record_pronunciation_attempt.session_id
    and r.round_number = record_pronunciation_attempt.round_number
    and r.question = record_pronunciation_attempt.question;

  if next_attempt > 4 then raise invalid_parameter_value; end if;

  insert into public.pronunciation_results (
    student_id, session_kind, session_id, round_number, question, attempt_number,
    status, confidence, reason, provider, model_version
  ) values (
    learner, session_kind, session_id, round_number, question, next_attempt,
    status, confidence, nullif(trim(reason), ''), trim(provider), trim(model_version)
  );

  should_finalize := status in ('correct', 'unavailable') or next_attempt >= 4;
  if should_finalize then
    final_reason := case
      when status = 'correct' then null
      else coalesce(nullif(trim(reason), ''),
        case when status = 'issue' then 'pronunciation_issue' else 'provider_unavailable' end)
    end;
    received_at := clock_timestamp();

    if session_kind = 'check' then
      update public.assignment_check_questions q
      set pronunciation_status = status, pronunciation_reason = final_reason,
        pronunciation_recorded_at = received_at
      where q.assignment_id = session_id and q.question = record_pronunciation_attempt.question;
    elsif session_kind = 'followup' then
      update public.assignment_followup_questions q
      set pronunciation_status = status, pronunciation_reason = final_reason,
        pronunciation_recorded_at = received_at
      where q.assignment_id = session_id and q.round_number = record_pronunciation_attempt.round_number
        and q.kind = 'retake' and q.question = record_pronunciation_attempt.question;
    else
      perform private.apply_review_outcome(learner, qrow.word_version_id, 'review',
        session_id::text || '/' || question, received_at, qrow.verdict, status, qrow.response_ms);
      update public.review_session_questions q
      set pronunciation_status = status, pronunciation_reason = final_reason,
        pronunciation_recorded_at = received_at
      where q.session_id = session_id and q.question = record_pronunciation_attempt.question;
    end if;

    return jsonb_build_object(
      'finalized', true,
      'final_status', status,
      'attempts_used', next_attempt,
      'max_attempts', 4,
      'reference_audio', null
    );
  end if;

  return jsonb_build_object(
    'finalized', false,
    'final_status', null,
    'attempts_used', next_attempt,
    'max_attempts', 4,
    'reference_audio', qrow.audio
  );
end
$$;

revoke all on function private.lookup_pronunciation_question(uuid,text,uuid,integer,integer) from public, anon, authenticated;
revoke all on function public.pronunciation_question_context(text,uuid,integer,integer),
  public.record_pronunciation_attempt(text,uuid,integer,integer,text,numeric,text,text,text)
  from public, anon, authenticated;
grant execute on function public.pronunciation_question_context(text,uuid,integer,integer),
  public.record_pronunciation_attempt(text,uuid,integer,integer,text,numeric,text,text,text)
  to authenticated;
