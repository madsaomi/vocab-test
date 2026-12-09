-- SPEC §12: API v1 session answer submission and completion RPCs.
-- Provides:
--   1. public.session_answer_events: per-learner idempotency ledger keyed by (student_id, client_event_id).
--   2. public.submit_session_answer(...): authenticated student RPC with idempotency before kind inference,
--      advisory locking, step/question validation, rate limiting, and strict answer-key/audio concealment
--      before the first pronunciation attempt (or unavailable) completes.
--   3. public.finish_session(...): authenticated student RPC that validates session completion, finalizes
--      scores idempotently, and filters missed words through private.pending_assessment_senses(auth.uid()).

create table public.session_answer_events (
  student_id uuid not null references public.profiles(id),
  session_kind text not null check (session_kind in ('check', 'followup', 'review')),
  session_id uuid not null,
  round_number integer not null default 0 check (round_number >= 0),
  question integer not null check (question >= 1),
  step text not null check (step in ('write', 'correction_write')),
  client_event_id text not null check (length(btrim(client_event_id)) between 1 and 120),
  created_at timestamptz not null default now(),
  primary key (student_id, client_event_id)
);

create index session_answer_events_session_idx
  on public.session_answer_events (student_id, session_kind, session_id);

alter table public.session_answer_events enable row level security;
revoke all on public.session_answer_events from public, anon, authenticated;

create function public.submit_session_answer(
  target uuid,
  question integer,
  written text,
  client_event_id text,
  session_kind text default null,
  round_number integer default null,
  step text default null
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  learner uuid := auth.uid();
  trimmed_event_id text;
  normalized_step text;
  effective_written text;
  existing public.session_answer_events%rowtype;
  resolved_kind text;
  resolved_round integer;
  effective_step text;
  answer_normalized text;
  assignment public.assignments%rowtype;
  check_session public.assignment_checks%rowtype;
  check_item record;
  latest public.assignment_followup_rounds%rowtype;
  followup_item record;
  review public.review_sessions%rowtype;
  review_item record;
  settings public.review_settings%rowtype;
  correction_due timestamptz;
  received_at timestamptz;
  response_time integer;
  graded record;
  revealed boolean;
  response jsonb;
begin
  if not private.has_role('student') then
    raise insufficient_privilege;
  end if;

  trimmed_event_id := btrim(coalesce(submit_session_answer.client_event_id, ''));
  if submit_session_answer.target is null
    or submit_session_answer.question is null or submit_session_answer.question < 1
    or (submit_session_answer.written is null
      and coalesce(submit_session_answer.step, '') not in ('skip', 'correction_skip'))
    or (submit_session_answer.written is not null and length(submit_session_answer.written) > 250)
    or submit_session_answer.client_event_id is null
    or length(trimmed_event_id) < 1 or length(trimmed_event_id) > 120
    or (submit_session_answer.session_kind is not null
      and submit_session_answer.session_kind not in ('check', 'followup', 'review'))
    or (submit_session_answer.round_number is not null
      and submit_session_answer.round_number < 0)
    or (submit_session_answer.step is not null
      and submit_session_answer.step not in ('write', 'skip', 'correction_write', 'correction_skip'))
  then
    raise invalid_parameter_value;
  end if;

  normalized_step := case
    when submit_session_answer.step in ('write', 'skip') then 'write'
    when submit_session_answer.step in ('correction_write', 'correction_skip') then 'correction_write'
    else null
  end;

  -- Ownership verification (rejects missing or unowned sessions with 42501 -> HTTP 403).
  if submit_session_answer.session_kind = 'review' then
    if not exists (
      select 1 from public.review_sessions s
      where s.id = submit_session_answer.target and s.student_id = learner
    ) then
      raise insufficient_privilege;
    end if;
  elsif submit_session_answer.session_kind in ('check', 'followup') then
    if not exists (
      select 1 from public.assignments a
      where a.id = submit_session_answer.target and a.student_id = learner
    ) then
      raise insufficient_privilege;
    end if;
  else
    if not exists (
      select 1 from public.assignments a
      where a.id = submit_session_answer.target and a.student_id = learner
    ) and not exists (
      select 1 from public.review_sessions s
      where s.id = submit_session_answer.target and s.student_id = learner
    ) then
      raise insufficient_privilege;
    end if;
  end if;

  perform pg_advisory_xact_lock(hashtext('ans:' || learner::text || ':' || trimmed_event_id));

  -- Idempotency lookup MUST happen before session_kind inference so retrying an omitted-kind
  -- check request after followup begins still replays the original check answer.
  select * into existing
  from public.session_answer_events e
  where e.student_id = learner and e.client_event_id = trimmed_event_id;

  if found then
    if existing.session_id is distinct from submit_session_answer.target
      or existing.question is distinct from submit_session_answer.question
      or (submit_session_answer.session_kind is not null
        and existing.session_kind is distinct from submit_session_answer.session_kind)
      or (submit_session_answer.round_number is not null
        and existing.round_number is distinct from submit_session_answer.round_number)
      or (normalized_step is not null
        and existing.step is distinct from normalized_step)
    then
      raise exception using errcode = 'P0409', message = 'client_event_id_conflict';
    end if;

    perform private.enforce_rate_limit(
      case existing.session_kind
        when 'check' then 'check_step'
        when 'followup' then 'followup_step'
        else 'review_step'
      end
    );

    if existing.session_kind = 'check' then
      select q.*, v.sense_id, v.content into check_item
      from public.assignment_check_questions q
      join public.assignment_items i on i.assignment_id = q.assignment_id and i.position = q.item_position
      join public.word_versions v on v.id = i.word_version_id
      where q.assignment_id = existing.session_id and q.question = existing.question;
      if not found then
        raise exception using errcode = 'P0409', message = 'session_not_started';
      end if;

      if check_item.pronunciation_status is null then
        return jsonb_build_object(
          'session_id', existing.session_id,
          'session_kind', 'check',
          'round_number', 0,
          'question', existing.question,
          'phase', 'pronunciation',
          'answer', check_item.raw_answer,
          'accepted', true,
          'replayed', true,
          'client_event_id', existing.client_event_id
        );
      end if;

      revealed := not exists (
        select 1 from private.pending_assessment_senses(learner) p where p.sense_id = check_item.sense_id
      );
      response := jsonb_build_object(
        'session_id', existing.session_id,
        'session_kind', 'check',
        'round_number', 0,
        'question', existing.question,
        'phase', 'feedback',
        'answer', check_item.raw_answer,
        'verdict', check_item.verdict,
        'pronunciation', check_item.pronunciation_status,
        'accepted', true,
        'replayed', true,
        'client_event_id', existing.client_event_id
      );
      if revealed then
        response := response || jsonb_build_object(
          'expected', check_item.content->>'word',
          'audio', check_item.content->>'audio'
        );
      end if;
      return response;

    elsif existing.session_kind = 'followup' then
      select q.*, v.sense_id, v.content into followup_item
      from public.assignment_followup_questions q
      join public.assignment_items i on i.assignment_id = q.assignment_id and i.position = q.item_position
      join public.word_versions v on v.id = i.word_version_id
      where q.assignment_id = existing.session_id
        and q.round_number = existing.round_number
        and q.kind = case when existing.step = 'correction_write' then 'correction' else 'retake' end
        and q.question = existing.question;
      if not found then
        raise exception using errcode = 'P0409', message = 'session_not_started';
      end if;

      if existing.step = 'correction_write' then
        revealed := not exists (
          select 1 from private.pending_assessment_senses(learner) p where p.sense_id = followup_item.sense_id
        );
        response := jsonb_build_object(
          'session_id', existing.session_id,
          'session_kind', 'followup',
          'round_number', existing.round_number,
          'question', existing.question,
          'phase', 'correction_feedback',
          'answer', followup_item.raw_answer,
          'verdict', followup_item.verdict,
          'accepted', true,
          'replayed', true,
          'client_event_id', existing.client_event_id
        );
        if revealed then
          response := response || jsonb_build_object(
            'expected', followup_item.content->>'word',
            'audio', followup_item.content->>'audio'
          );
        end if;
        return response;
      end if;

      if followup_item.pronunciation_status is null then
        return jsonb_build_object(
          'session_id', existing.session_id,
          'session_kind', 'followup',
          'round_number', existing.round_number,
          'question', existing.question,
          'phase', 'pronunciation',
          'answer', followup_item.raw_answer,
          'accepted', true,
          'replayed', true,
          'client_event_id', existing.client_event_id
        );
      end if;

      revealed := not exists (
        select 1 from private.pending_assessment_senses(learner) p where p.sense_id = followup_item.sense_id
      );
      response := jsonb_build_object(
        'session_id', existing.session_id,
        'session_kind', 'followup',
        'round_number', existing.round_number,
        'question', existing.question,
        'phase', 'feedback',
        'answer', followup_item.raw_answer,
        'verdict', followup_item.verdict,
        'pronunciation', followup_item.pronunciation_status,
        'accepted', true,
        'replayed', true,
        'client_event_id', existing.client_event_id
      );
      if revealed then
        response := response || jsonb_build_object(
          'expected', followup_item.content->>'word',
          'audio', followup_item.content->>'audio'
        );
      end if;
      return response;

    else
      select q.*, v.sense_id, v.content into review_item
      from public.review_session_questions q
      join public.word_versions v on v.id = q.word_version_id
      where q.session_id = existing.session_id and q.question = existing.question;
      if not found then
        raise exception using errcode = 'P0409', message = 'session_not_started';
      end if;

      if review_item.pronunciation_status is null then
        return jsonb_build_object(
          'session_id', existing.session_id,
          'session_kind', 'review',
          'round_number', 0,
          'question', existing.question,
          'phase', 'pronunciation',
          'answer', review_item.raw_answer,
          'accepted', true,
          'replayed', true,
          'client_event_id', existing.client_event_id
        );
      end if;

      revealed := not exists (
        select 1 from private.pending_assessment_senses(learner) p where p.sense_id = review_item.sense_id
      );
      response := jsonb_build_object(
        'session_id', existing.session_id,
        'session_kind', 'review',
        'round_number', 0,
        'question', existing.question,
        'phase', 'feedback',
        'answer', review_item.raw_answer,
        'verdict', review_item.verdict,
        'pronunciation', review_item.pronunciation_status,
        'accepted', true,
        'replayed', true,
        'client_event_id', existing.client_event_id
      );
      if revealed then
        response := response || jsonb_build_object(
          'expected', review_item.content->>'word',
          'audio', review_item.content->>'audio'
        );
      end if;
      return response;
    end if;
  end if;

  -- New submission: resolve session_kind if omitted.
  if submit_session_answer.session_kind is not null then
    resolved_kind := submit_session_answer.session_kind;
  elsif exists (
    select 1 from public.review_sessions s
    where s.id = submit_session_answer.target and s.student_id = learner
  ) then
    resolved_kind := 'review';
  elsif (submit_session_answer.round_number is not null and submit_session_answer.round_number > 0)
    or exists (
      select 1 from public.assignment_checks c
      where c.assignment_id = submit_session_answer.target and c.finished_at is not null
    )
  then
    resolved_kind := 'followup';
  else
    resolved_kind := 'check';
  end if;

  effective_written := case
    when submit_session_answer.step in ('skip', 'correction_skip') then ''
    else submit_session_answer.written
  end;
  answer_normalized := lower(regexp_replace(normalize(effective_written), '^[[:space:]]+|[[:space:]]+$', '', 'g'));

  if resolved_kind = 'check' then
    if submit_session_answer.round_number is not null and submit_session_answer.round_number <> 0 then
      raise invalid_parameter_value;
    end if;
    resolved_round := 0;

    select * into assignment
    from public.assignments a
    where a.id = submit_session_answer.target and a.student_id = learner
    for update;
    if not found then raise insufficient_privilege; end if;

    perform private.enforce_rate_limit('check_step');

    select * into check_session
    from public.assignment_checks c
    where c.assignment_id = submit_session_answer.target
    for update;
    if not found then
      raise exception using errcode = 'P0409', message = 'session_not_started';
    end if;
    if check_session.finished_at is not null then
      raise exception using errcode = 'P0409', message = 'session_finished';
    end if;

    effective_step := coalesce(normalized_step, 'write');
    if effective_step <> 'write' then
      raise invalid_parameter_value;
    end if;

    select q.*, i.word_version_id, v.sense_id, v.content into check_item
    from public.assignment_check_questions q
    join public.assignment_items i on i.assignment_id = q.assignment_id and i.position = q.item_position
    join public.word_versions v on v.id = i.word_version_id
    where q.assignment_id = submit_session_answer.target and q.question = check_session.current_question
    for update of q;

    if submit_session_answer.question = check_session.current_question + 1 then
      if check_item.answered_at is not null and check_item.pronunciation_status is not null
        and exists (
          select 1 from public.assignment_check_questions q
          where q.assignment_id = submit_session_answer.target and q.question = check_session.current_question + 1
        )
      then
        update public.assignment_checks c
        set current_question = check_session.current_question + 1
        where c.assignment_id = submit_session_answer.target;
        check_session.current_question := check_session.current_question + 1;

        select q.*, i.word_version_id, v.sense_id, v.content into check_item
        from public.assignment_check_questions q
        join public.assignment_items i on i.assignment_id = q.assignment_id and i.position = q.item_position
        join public.word_versions v on v.id = i.word_version_id
        where q.assignment_id = submit_session_answer.target and q.question = check_session.current_question
        for update of q;
      else
        raise exception using errcode = 'P0409', message = 'question_out_of_order';
      end if;
    elsif submit_session_answer.question <> check_session.current_question then
      raise exception using errcode = 'P0409', message = 'question_out_of_order';
    end if;

    if check_item.answered_at is not null then
      raise exception using errcode = 'P0409', message = 'already_answered';
    end if;

    select * into strict graded
    from private.grade_assignment_answer(check_item.word_version_id, answer_normalized);

    update public.assignment_check_questions q
    set raw_answer = effective_written,
      normalized_answer = answer_normalized,
      verdict = graded.verdict,
      grading_reason = graded.reason,
      answered_at = now()
    where q.assignment_id = submit_session_answer.target and q.question = check_session.current_question;

    insert into public.session_answer_events (
      student_id, session_kind, session_id, round_number, question, step, client_event_id
    ) values (
      learner, 'check', submit_session_answer.target, 0, check_session.current_question, 'write', trimmed_event_id
    );

    return jsonb_build_object(
      'session_id', submit_session_answer.target,
      'session_kind', 'check',
      'round_number', 0,
      'question', check_session.current_question,
      'phase', 'pronunciation',
      'answer', effective_written,
      'accepted', true,
      'replayed', false,
      'client_event_id', trimmed_event_id
    );

  elsif resolved_kind = 'followup' then
    select * into assignment
    from public.assignments a
    where a.id = submit_session_answer.target and a.student_id = learner
    for update;
    if not found then raise insufficient_privilege; end if;

    perform private.enforce_rate_limit('followup_step');

    if not exists (
      select 1 from public.assignment_checks c
      where c.assignment_id = submit_session_answer.target and c.finished_at is not null
    ) then
      raise exception using errcode = 'P0409', message = 'session_not_started';
    end if;

    if assignment.completed_at is not null then
      raise exception using errcode = 'P0409', message = 'session_finished';
    end if;

    select * into latest
    from public.assignment_followup_rounds r
    where r.assignment_id = submit_session_answer.target
    order by r.round_number desc
    limit 1
    for update;
    if not found then
      raise exception using errcode = 'P0409', message = 'session_not_started';
    end if;

    if submit_session_answer.round_number is not null then
      if submit_session_answer.round_number = 0 then
        raise invalid_parameter_value;
      elsif submit_session_answer.round_number < latest.round_number then
        raise exception using errcode = 'P0409', message = 'session_finished';
      elsif submit_session_answer.round_number > latest.round_number then
        raise exception using errcode = 'P0409', message = 'session_not_started';
      end if;
    end if;

    if latest.phase = 'finished' then
      raise exception using errcode = 'P0409', message = 'session_finished';
    elsif latest.phase not in ('correction', 'retake') then
      raise exception using errcode = 'P0409', message = 'session_not_started';
    end if;

    resolved_round := latest.round_number;
    effective_step := coalesce(
      normalized_step,
      case when latest.phase = 'correction' then 'correction_write' else 'write' end
    );
    if (latest.phase = 'correction' and effective_step <> 'correction_write')
      or (latest.phase = 'retake' and effective_step <> 'write')
    then
      raise invalid_parameter_value;
    end if;

    select q.*, i.word_version_id, v.sense_id, v.content into followup_item
    from public.assignment_followup_questions q
    join public.assignment_items i on i.assignment_id = q.assignment_id and i.position = q.item_position
    join public.word_versions v on v.id = i.word_version_id
    where q.assignment_id = submit_session_answer.target
      and q.round_number = resolved_round
      and q.kind = latest.phase
      and q.question = latest.current_question
    for update of q;

    if submit_session_answer.question = latest.current_question + 1 then
      if followup_item.answered_at is not null
        and (latest.phase = 'correction' or followup_item.pronunciation_status is not null)
        and exists (
          select 1 from public.assignment_followup_questions q
          where q.assignment_id = submit_session_answer.target
            and q.round_number = resolved_round
            and q.kind = latest.phase
            and q.question = latest.current_question + 1
        )
      then
        update public.assignment_followup_rounds r
        set current_question = latest.current_question + 1
        where r.assignment_id = submit_session_answer.target and r.round_number = resolved_round;
        latest.current_question := latest.current_question + 1;

        select q.*, i.word_version_id, v.sense_id, v.content into followup_item
        from public.assignment_followup_questions q
        join public.assignment_items i on i.assignment_id = q.assignment_id and i.position = q.item_position
        join public.word_versions v on v.id = i.word_version_id
        where q.assignment_id = submit_session_answer.target
          and q.round_number = resolved_round
          and q.kind = latest.phase
          and q.question = latest.current_question
        for update of q;
      else
        raise exception using errcode = 'P0409', message = 'question_out_of_order';
      end if;
    elsif submit_session_answer.question <> latest.current_question then
      raise exception using errcode = 'P0409', message = 'question_out_of_order';
    end if;

    if followup_item.answered_at is not null then
      raise exception using errcode = 'P0409', message = 'already_answered';
    end if;

    select * into strict graded
    from private.grade_assignment_answer(followup_item.word_version_id, answer_normalized);

    update public.assignment_followup_questions q
    set raw_answer = effective_written,
      normalized_answer = answer_normalized,
      verdict = graded.verdict,
      grading_reason = graded.reason,
      answered_at = now()
    where q.assignment_id = submit_session_answer.target
      and q.round_number = resolved_round
      and q.kind = latest.phase
      and q.question = latest.current_question;

    if latest.phase = 'correction' then
      select * into strict settings from public.review_settings s where s.id;
      correction_due := now() + make_interval(mins => settings.short_minutes);
      update public.learner_word_state w
      set next_due_at = correction_due,
        next_interval = '2h',
        mastered_at = null
      where w.student_id = learner
        and w.sense_id = followup_item.sense_id
        and w.weak
        and (w.next_due_at is null or w.next_due_at < correction_due);
    end if;

    insert into public.session_answer_events (
      student_id, session_kind, session_id, round_number, question, step, client_event_id
    ) values (
      learner, 'followup', submit_session_answer.target, resolved_round,
      latest.current_question, effective_step, trimmed_event_id
    );

    if latest.phase = 'retake' then
      return jsonb_build_object(
        'session_id', submit_session_answer.target,
        'session_kind', 'followup',
        'round_number', resolved_round,
        'question', latest.current_question,
        'phase', 'pronunciation',
        'answer', effective_written,
        'accepted', true,
        'replayed', false,
        'client_event_id', trimmed_event_id
      );
    end if;

    revealed := not exists (
      select 1 from private.pending_assessment_senses(learner) p where p.sense_id = followup_item.sense_id
    );
    response := jsonb_build_object(
      'session_id', submit_session_answer.target,
      'session_kind', 'followup',
      'round_number', resolved_round,
      'question', latest.current_question,
      'phase', 'correction_feedback',
      'answer', effective_written,
      'verdict', graded.verdict,
      'accepted', true,
      'replayed', false,
      'client_event_id', trimmed_event_id
    );
    if revealed then
      response := response || jsonb_build_object(
        'expected', followup_item.content->>'word',
        'audio', followup_item.content->>'audio'
      );
    end if;
    return response;

  else
    if submit_session_answer.round_number is not null and submit_session_answer.round_number <> 0 then
      raise invalid_parameter_value;
    end if;
    resolved_round := 0;

    select * into review
    from public.review_sessions s
    where s.id = submit_session_answer.target and s.student_id = learner
    for update;
    if not found then raise insufficient_privilege; end if;

    perform private.enforce_rate_limit('review_step');

    if review.finished_at is not null then
      raise exception using errcode = 'P0409', message = 'session_finished';
    end if;

    effective_step := coalesce(normalized_step, 'write');
    if effective_step <> 'write' then
      raise invalid_parameter_value;
    end if;

    select q.*, v.sense_id, v.content into review_item
    from public.review_session_questions q
    join public.word_versions v on v.id = q.word_version_id
    where q.session_id = submit_session_answer.target and q.question = review.current_question
    for update of q;

    if submit_session_answer.question = review.current_question + 1 then
      if review_item.answered_at is not null and review_item.pronunciation_status is not null
        and exists (
          select 1 from public.review_session_questions q
          where q.session_id = submit_session_answer.target and q.question = review.current_question + 1
        )
      then
        update public.review_session_questions q
        set presented_at = clock_timestamp()
        where q.session_id = submit_session_answer.target and q.question = review.current_question + 1;

        update public.review_sessions s
        set current_question = review.current_question + 1
        where s.id = submit_session_answer.target;
        review.current_question := review.current_question + 1;

        select q.*, v.sense_id, v.content into review_item
        from public.review_session_questions q
        join public.word_versions v on v.id = q.word_version_id
        where q.session_id = submit_session_answer.target and q.question = review.current_question
        for update of q;
      else
        raise exception using errcode = 'P0409', message = 'question_out_of_order';
      end if;
    elsif submit_session_answer.question <> review.current_question then
      raise exception using errcode = 'P0409', message = 'question_out_of_order';
    end if;

    if review_item.answered_at is not null then
      raise exception using errcode = 'P0409', message = 'already_answered';
    end if;

    received_at := clock_timestamp();
    response_time := least(2147483647, greatest(0,
      floor(1000 * extract(epoch from received_at - coalesce(review_item.presented_at, received_at)))))::integer;

    select * into strict graded
    from private.grade_assignment_answer(review_item.word_version_id, answer_normalized);

    update public.review_session_questions q
    set raw_answer = effective_written,
      normalized_answer = answer_normalized,
      verdict = graded.verdict,
      grading_reason = graded.reason,
      answered_at = received_at,
      response_ms = response_time
    where q.session_id = submit_session_answer.target and q.question = review.current_question;

    insert into public.session_answer_events (
      student_id, session_kind, session_id, round_number, question, step, client_event_id
    ) values (
      learner, 'review', submit_session_answer.target, 0, review.current_question, 'write', trimmed_event_id
    );

    return jsonb_build_object(
      'session_id', submit_session_answer.target,
      'session_kind', 'review',
      'round_number', 0,
      'question', review.current_question,
      'phase', 'pronunciation',
      'answer', effective_written,
      'accepted', true,
      'replayed', false,
      'client_event_id', trimmed_event_id
    );
  end if;
end
$$;

revoke all on function public.submit_session_answer(uuid, integer, text, text, text, integer, text)
  from public, anon, authenticated;
grant execute on function public.submit_session_answer(uuid, integer, text, text, text, integer, text)
  to authenticated;

create function public.finish_session(
  target uuid,
  session_kind text default null,
  round_number integer default null
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  learner uuid := auth.uid();
  resolved_kind text;
  assignment public.assignments%rowtype;
  check_session public.assignment_checks%rowtype;
  latest public.assignment_followup_rounds%rowtype;
  review public.review_sessions%rowtype;
  total integer;
  completed_count integer;
  correct integer;
  first_correct integer;
  required integer;
  already_finished boolean;
  missed jsonb;
begin
  if not private.has_role('student') then
    raise insufficient_privilege;
  end if;

  if finish_session.target is null
    or (finish_session.session_kind is not null
      and finish_session.session_kind not in ('check', 'followup', 'review'))
    or (finish_session.round_number is not null and finish_session.round_number < 0)
  then
    raise invalid_parameter_value;
  end if;

  if finish_session.session_kind = 'review' then
    if not exists (
      select 1 from public.review_sessions s
      where s.id = finish_session.target and s.student_id = learner
    ) then
      raise insufficient_privilege;
    end if;
  elsif finish_session.session_kind in ('check', 'followup') then
    if not exists (
      select 1 from public.assignments a
      where a.id = finish_session.target and a.student_id = learner
    ) then
      raise insufficient_privilege;
    end if;
  else
    if not exists (
      select 1 from public.assignments a
      where a.id = finish_session.target and a.student_id = learner
    ) and not exists (
      select 1 from public.review_sessions s
      where s.id = finish_session.target and s.student_id = learner
    ) then
      raise insufficient_privilege;
    end if;
  end if;

  if finish_session.session_kind is not null then
    resolved_kind := finish_session.session_kind;
  elsif exists (
    select 1 from public.review_sessions s
    where s.id = finish_session.target and s.student_id = learner
  ) then
    resolved_kind := 'review';
  elsif (finish_session.round_number is not null and finish_session.round_number > 0)
    or exists (
      select 1 from public.assignment_followup_rounds r
      where r.assignment_id = finish_session.target
    )
  then
    resolved_kind := 'followup';
  else
    resolved_kind := 'check';
  end if;

  if resolved_kind = 'check' then
    if finish_session.round_number is not null and finish_session.round_number <> 0 then
      raise invalid_parameter_value;
    end if;

    select * into assignment
    from public.assignments a
    where a.id = finish_session.target and a.student_id = learner
    for update;
    if not found then raise insufficient_privilege; end if;

    perform private.enforce_rate_limit('check_step');

    select * into check_session
    from public.assignment_checks c
    where c.assignment_id = finish_session.target
    for update;
    if not found then
      raise exception using errcode = 'P0409', message = 'session_not_started';
    end if;

    select count(*)::integer,
      count(*) filter (where q.answered_at is not null and q.pronunciation_status is not null)::integer,
      count(*) filter (where q.verdict in ('correct', 'spelling'))::integer
    into total, completed_count, correct
    from public.assignment_check_questions q
    where q.assignment_id = finish_session.target;

    if total = 0 or completed_count < total then
      raise exception using errcode = 'P0409', message = 'session_incomplete';
    end if;

    required := (4 * total + 4) / 5;
    already_finished := check_session.finished_at is not null;

    if not already_finished then
      update public.assignment_checks c
      set finished_at = now()
      where c.assignment_id = finish_session.target;
      if correct >= required then
        update public.assignments a
        set completed_at = now()
        where a.id = finish_session.target and a.completed_at is null;
      end if;
    end if;

    select coalesce(jsonb_agg(jsonb_build_object(
      'expected', v.content->>'word',
      'prompt', v.content->>'translation',
      'answer', q.raw_answer,
      'verdict', q.verdict
    ) order by q.question), '[]'::jsonb) into missed
    from public.assignment_check_questions q
    join public.assignment_items i on i.assignment_id = q.assignment_id and i.position = q.item_position
    join public.word_versions v on v.id = i.word_version_id
    where q.assignment_id = finish_session.target
      and q.verdict in ('incorrect', 'spelling')
      and not exists (select 1 from private.pending_assessment_senses(learner) p where p.sense_id = v.sense_id);

    return jsonb_build_object(
      'session_id', finish_session.target,
      'session_kind', 'check',
      'phase', 'result',
      'already_finished', already_finished,
      'correct', correct,
      'total', total,
      'required', required,
      'passed', correct >= required,
      'missed', missed
    );

  elsif resolved_kind = 'followup' then
    select * into assignment
    from public.assignments a
    where a.id = finish_session.target and a.student_id = learner
    for update;
    if not found then raise insufficient_privilege; end if;

    perform private.enforce_rate_limit('followup_step');

    select * into latest
    from public.assignment_followup_rounds r
    where r.assignment_id = finish_session.target
    order by r.round_number desc
    limit 1
    for update;
    if not found then
      raise exception using errcode = 'P0409', message = 'session_not_started';
    end if;

    if finish_session.round_number is not null then
      if finish_session.round_number = 0 then
        raise invalid_parameter_value;
      elsif finish_session.round_number is distinct from latest.round_number then
        raise exception using errcode = 'P0409', message = 'session_not_started';
      end if;
    end if;

    if latest.phase = 'correction' then
      select count(*)::integer,
        count(*) filter (where q.answered_at is not null)::integer
      into total, completed_count
      from public.assignment_followup_questions q
      where q.assignment_id = finish_session.target
        and q.round_number = latest.round_number
        and q.kind = 'correction';

      if total = 0 or completed_count < total then
        raise exception using errcode = 'P0409', message = 'session_incomplete';
      end if;

      update public.assignment_followup_rounds r
      set phase = 'retake_ready'
      where r.assignment_id = finish_session.target and r.round_number = latest.round_number;

      return jsonb_build_object(
        'session_id', finish_session.target,
        'session_kind', 'followup',
        'round_number', latest.round_number,
        'round', latest.round_number,
        'phase', 'retake_ready',
        'already_finished', false
      );

    elsif latest.phase = 'retake_ready' then
      return jsonb_build_object(
        'session_id', finish_session.target,
        'session_kind', 'followup',
        'round_number', latest.round_number,
        'round', latest.round_number,
        'phase', 'retake_ready',
        'already_finished', true
      );

    elsif latest.phase = 'retake' then
      select count(*)::integer,
        count(*) filter (where q.answered_at is not null and q.pronunciation_status is not null)::integer
      into total, completed_count
      from public.assignment_followup_questions q
      where q.assignment_id = finish_session.target
        and q.round_number = latest.round_number
        and q.kind = 'retake';

      if total = 0 or completed_count < total then
        raise exception using errcode = 'P0409', message = 'session_incomplete';
      end if;

      select count(*)::integer, count(*) filter (where a.verdict in ('correct', 'spelling'))::integer
      into total, first_correct
      from private.assignment_independent_answers(finish_session.target, 0) a;

      select count(*) filter (where a.verdict in ('correct', 'spelling'))::integer
      into correct
      from private.assignment_independent_answers(finish_session.target, latest.round_number) a;

      required := (4 * total + 4) / 5;

      update public.assignment_followup_rounds r
      set phase = 'finished', finished_at = now(), correct_count = correct
      where r.assignment_id = finish_session.target and r.round_number = latest.round_number;

      if correct >= required then
        update public.assignments a
        set completed_at = now()
        where a.id = finish_session.target and a.completed_at is null;
        assignment.completed_at := coalesce(assignment.completed_at, now());
      end if;

      select coalesce(jsonb_agg(jsonb_build_object(
        'expected', v.content->>'word',
        'prompt', v.content->>'translation',
        'answer', a.raw_answer,
        'verdict', a.verdict
      ) order by a.question), '[]'::jsonb) into missed
      from private.assignment_independent_answers(finish_session.target, latest.round_number) a
      join public.assignment_items i on i.assignment_id = finish_session.target and i.position = a.item_position
      join public.word_versions v on v.id = i.word_version_id
      where a.verdict in ('incorrect', 'spelling')
        and not exists (select 1 from private.pending_assessment_senses(learner) p where p.sense_id = v.sense_id);

      return jsonb_build_object(
        'session_id', finish_session.target,
        'session_kind', 'followup',
        'round_number', latest.round_number,
        'phase', 'result',
        'already_finished', false,
        'first_correct', first_correct,
        'correct', correct,
        'total', total,
        'required', required,
        'passed', correct >= required,
        'attempts', latest.round_number + 1,
        'pause', latest.round_number > 0 and latest.round_number % 2 = 0 and assignment.completed_at is null,
        'next_round', latest.round_number + 1,
        'missed', missed
      );

    elsif latest.phase = 'finished' then
      select count(*)::integer, count(*) filter (where a.verdict in ('correct', 'spelling'))::integer
      into total, first_correct
      from private.assignment_independent_answers(finish_session.target, 0) a;

      required := (4 * total + 4) / 5;
      correct := coalesce(latest.correct_count, first_correct);

      select coalesce(jsonb_agg(jsonb_build_object(
        'expected', v.content->>'word',
        'prompt', v.content->>'translation',
        'answer', a.raw_answer,
        'verdict', a.verdict
      ) order by a.question), '[]'::jsonb) into missed
      from private.assignment_independent_answers(finish_session.target, latest.round_number) a
      join public.assignment_items i on i.assignment_id = finish_session.target and i.position = a.item_position
      join public.word_versions v on v.id = i.word_version_id
      where a.verdict in ('incorrect', 'spelling')
        and not exists (select 1 from private.pending_assessment_senses(learner) p where p.sense_id = v.sense_id);

      return jsonb_build_object(
        'session_id', finish_session.target,
        'session_kind', 'followup',
        'round_number', latest.round_number,
        'phase', 'result',
        'already_finished', true,
        'first_correct', first_correct,
        'correct', correct,
        'total', total,
        'required', required,
        'passed', correct >= required,
        'attempts', latest.round_number + 1,
        'pause', latest.round_number > 0 and latest.round_number % 2 = 0 and assignment.completed_at is null,
        'next_round', latest.round_number + 1,
        'missed', missed
      );

    else
      raise exception using errcode = 'P0409', message = 'session_incomplete';
    end if;

  else
    if finish_session.round_number is not null and finish_session.round_number <> 0 then
      raise invalid_parameter_value;
    end if;

    select * into review
    from public.review_sessions s
    where s.id = finish_session.target and s.student_id = learner
    for update;
    if not found then raise insufficient_privilege; end if;

    perform private.enforce_rate_limit('review_step');

    select count(*)::integer,
      count(*) filter (where q.answered_at is not null and q.pronunciation_status is not null)::integer,
      count(*) filter (where q.verdict in ('correct', 'spelling'))::integer
    into total, completed_count, correct
    from public.review_session_questions q
    where q.session_id = finish_session.target;

    if total = 0 or completed_count < total then
      raise exception using errcode = 'P0409', message = 'session_incomplete';
    end if;

    already_finished := review.finished_at is not null;
    if not already_finished then
      update public.review_sessions s
      set finished_at = clock_timestamp()
      where s.id = finish_session.target;
    end if;

    select coalesce(jsonb_agg(jsonb_build_object(
      'expected', v.content->>'word',
      'prompt', v.content->>'translation',
      'answer', q.raw_answer,
      'verdict', q.verdict
    ) order by q.question), '[]'::jsonb) into missed
    from public.review_session_questions q
    join public.word_versions v on v.id = q.word_version_id
    where q.session_id = finish_session.target
      and q.verdict in ('incorrect', 'spelling')
      and not exists (select 1 from private.pending_assessment_senses(learner) p where p.sense_id = v.sense_id);

    return jsonb_build_object(
      'session_id', finish_session.target,
      'id', finish_session.target,
      'session_kind', 'review',
      'phase', 'result',
      'already_finished', already_finished,
      'correct', correct,
      'total', total,
      'missed', missed
    );
  end if;
end
$$;

revoke all on function public.finish_session(uuid, text, integer)
  from public, anon, authenticated;
grant execute on function public.finish_session(uuid, text, integer)
  to authenticated;
