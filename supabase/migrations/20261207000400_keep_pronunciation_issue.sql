-- SPEC §6: after up to three extra attempts a persisting problem is still counted by the written
-- answer and the teacher sees Pronunciation Issue; "unavailable" means only that no reliable assessment
-- exists. Before this migration, once a question had attempts with status 'issue', a later
-- 'unavailable' (the "continue without assessment" button -> advance_* step 'unavailable', or an
-- unavailable_reason / provider 'unavailable' -> record_pronunciation_attempt) overwrote the final
-- status with 'unavailable', hiding the issue from the teacher and from the review scheduler.
-- Now a later 'unavailable' keeps the final status 'issue' with the latest issue reason. A question
-- without an earlier 'issue' attempt still becomes 'unavailable' as before.
-- Function bodies are copied from their latest definitions (20261206000200, 20261206000400,
-- 20261206000600, 20261207000100) with only the pronunciation-status lines changed.

-- Latest 'issue' reason recorded for a question, or null when no attempt returned 'issue'.
create function private.pronunciation_issue_reason(
  learner uuid,
  p_session_kind text,
  p_session_id uuid,
  p_round_number integer,
  p_question integer
)
returns text language sql stable set search_path = ''
as $$
  select coalesce(nullif(trim(r.reason), ''), 'pronunciation_issue')
  from public.pronunciation_results r
  where r.student_id = pronunciation_issue_reason.learner
    and r.session_kind = pronunciation_issue_reason.p_session_kind
    and r.session_id = pronunciation_issue_reason.p_session_id
    and r.round_number = pronunciation_issue_reason.p_round_number
    and r.question = pronunciation_issue_reason.p_question
    and r.status = 'issue'
  order by r.attempt_number desc
  limit 1
$$;
revoke all on function private.pronunciation_issue_reason(uuid, text, uuid, integer, integer)
  from public, anon, authenticated;

create or replace function public.advance_assignment_check(target uuid, question integer, step text, written text default null)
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
  issue_reason text;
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
    issue_reason := private.pronunciation_issue_reason(assignment.student_id, 'check',
      advance_assignment_check.target, 0, check_session.current_question);
    update public.assignment_check_questions q
    set pronunciation_status = case when issue_reason is null then 'unavailable' else 'issue' end,
      pronunciation_reason = coalesce(issue_reason, 'provider_not_configured'),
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

revoke all on function public.advance_assignment_check(uuid, integer, text, text) from public, anon, authenticated;
grant execute on function public.advance_assignment_check(uuid, integer, text, text) to authenticated;

create or replace function public.advance_assignment_followup(target uuid, round_number integer, question integer,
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
  issue_reason text;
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
    issue_reason := private.pronunciation_issue_reason(assignment.student_id, 'followup',
      advance_assignment_followup.target, last_round, latest.current_question);
    update public.assignment_followup_questions q
    set pronunciation_status = case when issue_reason is null then 'unavailable' else 'issue' end,
      pronunciation_reason = coalesce(issue_reason, 'provider_not_configured'),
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

revoke all on function public.advance_assignment_followup(uuid, integer, integer, text, text)
  from public, anon, authenticated;
grant execute on function public.advance_assignment_followup(uuid, integer, integer, text, text) to authenticated;

create or replace function public.advance_review_session(target uuid, question integer, step text, written text default null)
returns void language plpgsql security definer set search_path = ''
as $$
declare
  review public.review_sessions%rowtype;
  item public.review_session_questions%rowtype;
  answer_normalized text;
  received_at timestamptz;
  response_time integer;
  issue_reason text;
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
    issue_reason := private.pronunciation_issue_reason(review.student_id, 'review',
      advance_review_session.target, 0, review.current_question);
    perform private.apply_review_outcome(review.student_id, item.word_version_id, 'review',
      target::text || '/' || item.question, received_at, item.verdict,
      case when issue_reason is null then 'unavailable' else 'issue' end, item.response_ms);
    update public.review_session_questions q
    set pronunciation_status = case when issue_reason is null then 'unavailable' else 'issue' end,
      pronunciation_reason = coalesce(issue_reason, 'provider_not_configured'),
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

revoke all on function public.advance_review_session(uuid, integer, text, text) from public, anon, authenticated;
grant execute on function public.advance_review_session(uuid, integer, text, text) to authenticated;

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
  final_status text;
  issue_reason text;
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
    final_status := record_pronunciation_attempt.status;
    if final_status = 'unavailable' then
      issue_reason := private.pronunciation_issue_reason(learner, record_pronunciation_attempt.session_kind,
        record_pronunciation_attempt.session_id, record_pronunciation_attempt.round_number,
        record_pronunciation_attempt.question);
      if issue_reason is not null then final_status := 'issue'; end if;
    end if;
    final_reason := case
      when final_status = 'correct' then null
      when issue_reason is not null then issue_reason
      else coalesce(nullif(trim(reason), ''),
        case when status = 'issue' then 'pronunciation_issue' else 'provider_unavailable' end)
    end;
    received_at := clock_timestamp();

    if session_kind = 'check' then
      update public.assignment_check_questions q
      set pronunciation_status = final_status, pronunciation_reason = final_reason,
        pronunciation_recorded_at = received_at
      where q.assignment_id = record_pronunciation_attempt.session_id
        and q.question = record_pronunciation_attempt.question;
    elsif session_kind = 'followup' then
      update public.assignment_followup_questions q
      set pronunciation_status = final_status, pronunciation_reason = final_reason,
        pronunciation_recorded_at = received_at
      where q.assignment_id = record_pronunciation_attempt.session_id
        and q.round_number = record_pronunciation_attempt.round_number
        and q.kind = 'retake' and q.question = record_pronunciation_attempt.question;
    else
      perform private.apply_review_outcome(learner, qrow.word_version_id, 'review',
        session_id::text || '/' || question, received_at, qrow.verdict, final_status, qrow.response_ms);
      update public.review_session_questions q
      set pronunciation_status = final_status, pronunciation_reason = final_reason,
        pronunciation_recorded_at = received_at
      where q.session_id = record_pronunciation_attempt.session_id
        and q.question = record_pronunciation_attempt.question;
    end if;

    return jsonb_build_object(
      'finalized', true,
      'final_status', final_status,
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
