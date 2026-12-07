-- Fix "column reference is ambiguous" (42702) in PL/pgSQL functions whose
-- parameters share names with table columns (plpgsql.variable_conflict = error),
-- and add the table-level revokes missing from focus telemetry tables.

-- focus_events / focus_settings: match every other table (no direct client access;
-- all reads/writes go through security definer functions).
revoke all on public.focus_events, public.focus_settings from public, anon, authenticated;

-- record_focus_event: ON CONFLICT inference elements are parsed as expressions, so
-- bare session_kind / session_id / client_event_id collided with the parameters.
-- The unique constraint is unnamed (auto-generated name), so the elements are
-- table-qualified instead; a parenthesised plain column Var is still inferred as
-- that column, so the arbiter is the same unique (student_id, session_kind,
-- session_id, client_event_id) constraint.
create or replace function public.record_focus_event(
  session_kind text,
  session_id uuid,
  round_number integer,
  question integer,
  phase text,
  signal text,
  started_at timestamptz,
  ended_at timestamptz,
  duration_ms integer,
  client_event_id text
)
returns void language plpgsql security definer set search_path = ''
as $$
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;

  if session_kind is null or session_kind not in ('check', 'followup', 'review')
    or session_id is null
    or round_number is null or round_number < 0
    or question is null or question < 0
    or phase is null or phase not in ('question', 'pronunciation', 'correction_question', 'feedback')
    or signal is null or signal not in ('visibility_hidden', 'window_blur', 'pagehide', 'paste_attempt', 'active_tick')
    or started_at is null or ended_at is null or not isfinite(started_at) or not isfinite(ended_at) or ended_at < started_at
    or duration_ms is null or duration_ms < 0 or duration_ms > 86400000
    or client_event_id is null or length(trim(client_event_id)) < 1 or length(trim(client_event_id)) > 120 then
    raise invalid_parameter_value;
  end if;

  if session_kind in ('check', 'followup') then
    if not exists (
      select 1 from public.assignments a where a.id = record_focus_event.session_id and a.student_id = auth.uid()
    ) then raise insufficient_privilege; end if;
  elsif session_kind = 'review' then
    if not exists (
      select 1 from public.review_sessions s where s.id = record_focus_event.session_id and s.student_id = auth.uid()
    ) then raise insufficient_privilege; end if;
  else
    raise insufficient_privilege;
  end if;

  insert into public.focus_events (
    student_id, session_kind, session_id, round_number, question, phase, signal,
    started_at, ended_at, duration_ms, client_event_id
  ) values (
    auth.uid(), session_kind, session_id, round_number, question, phase, signal,
    started_at, ended_at, duration_ms, trim(client_event_id)
  )
  -- No conflict target: listing columns here collides with same-named parameters (42702).
  -- The only other unique key is the generated uuid primary key, so behaviour is unchanged.
  on conflict do nothing;
end
$$;

revoke all on function public.record_focus_event(text,uuid,integer,integer,text,text,timestamptz,timestamptz,integer,text)
  from public, anon, authenticated;
grant execute on function public.record_focus_event(text,uuid,integer,integer,text,text,timestamptz,timestamptz,integer,text)
  to authenticated;

-- record_pronunciation_attempt: `q.session_id = session_id` on review_session_questions
-- collided with the session_id parameter. All parameter references inside the
-- UPDATE ... WHERE clauses are now qualified with the function name.
create or replace function public.record_pronunciation_attempt(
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
      set pronunciation_status = record_pronunciation_attempt.status, pronunciation_reason = final_reason,
        pronunciation_recorded_at = received_at
      where q.assignment_id = record_pronunciation_attempt.session_id
        and q.question = record_pronunciation_attempt.question;
    elsif session_kind = 'followup' then
      update public.assignment_followup_questions q
      set pronunciation_status = record_pronunciation_attempt.status, pronunciation_reason = final_reason,
        pronunciation_recorded_at = received_at
      where q.assignment_id = record_pronunciation_attempt.session_id
        and q.round_number = record_pronunciation_attempt.round_number
        and q.kind = 'retake' and q.question = record_pronunciation_attempt.question;
    else
      perform private.apply_review_outcome(learner, qrow.word_version_id, 'review',
        session_id::text || '/' || question, received_at, qrow.verdict, status, qrow.response_ms);
      update public.review_session_questions q
      set pronunciation_status = record_pronunciation_attempt.status, pronunciation_reason = final_reason,
        pronunciation_recorded_at = received_at
      where q.session_id = record_pronunciation_attempt.session_id
        and q.question = record_pronunciation_attempt.question;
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

revoke all on function public.record_pronunciation_attempt(text,uuid,integer,integer,text,numeric,text,text,text)
  from public, anon, authenticated;
grant execute on function public.record_pronunciation_attempt(text,uuid,integer,integer,text,numeric,text,text,text)
  to authenticated;
