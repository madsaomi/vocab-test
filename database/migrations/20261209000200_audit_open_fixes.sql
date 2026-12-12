-- Fixes for open audit items 1-6 (2026-12-09):
-- 1. Exclude words with pending correction from review sessions; answers seen in a concurrent
--    correction round do not count as independent successes in review.
-- 2. Count the 2h remedial review deadline from the correction itself (correction_write).
-- 3. Make record_pronunciation_attempt idempotent via attempt_key (no second attempt spent on retry).
-- 4. Parent digest lists each child's manager phone when children have different managers.
-- 5. Reuse unconfirmed guardian rows when reissuing a link code; support linking an existing guardian.
-- 6. Expose guardian contacts and link status in manager_dashboard.

-- ---------------------------------------------------------------------------------------------------
-- Bug 3: idempotency key on pronunciation_results
-- ---------------------------------------------------------------------------------------------------
alter table public.pronunciation_results add column attempt_key uuid;

create unique index pronunciation_results_attempt_key_idx
  on public.pronunciation_results (student_id, attempt_key)
  where attempt_key is not null;

-- ---------------------------------------------------------------------------------------------------
-- Bug 5: one-time cleanup of expired duplicate unconfirmed links and orphaned placeholder guardians
-- ---------------------------------------------------------------------------------------------------
delete from public.guardian_links gl
where gl.linked_at is null
  and gl.link_code_expires_at < now()
  and gl.id not in (
    select distinct on (sub.student_id) sub.id
    from public.guardian_links sub
    where sub.linked_at is null
    order by sub.student_id, sub.created_at desc, sub.id desc
  );

delete from public.guardians g
where g.telegram_chat_id is null
  and not exists (select 1 from public.guardian_links gl where gl.guardian_id = g.id)
  and not exists (select 1 from public.notifications n where n.guardian_id = g.id);

-- ---------------------------------------------------------------------------------------------------
-- Bug 1a: start_review_session excludes words with pending correction/retake
-- ---------------------------------------------------------------------------------------------------
-- Copied from 20261207000900_spec12_answers_and_rate_limits.sql. Change: exclude senses that belong
-- to an incomplete assignment whose initial check has already finished (correction/retake pending).
create or replace function public.start_review_session() returns uuid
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
  perform private.enforce_rate_limit('review_start');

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
      and not exists (
        select 1
        from public.assignments a
        join public.assignment_checks c on c.assignment_id = a.id
        join public.assignment_items i on i.assignment_id = a.id
        join public.word_versions iv on iv.id = i.word_version_id
        where a.student_id = learner
          and a.completed_at is null
          and c.finished_at is not null
          and iv.sense_id = w.sense_id
      )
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
revoke all on function public.start_review_session() from public, anon, authenticated;
grant execute on function public.start_review_session() to authenticated;

-- ---------------------------------------------------------------------------------------------------
-- Bug 1b: private.apply_review_outcome marks review answers as non-independent if revealed in correction
-- ---------------------------------------------------------------------------------------------------
-- Copied from 20261207000800_level_cefr_mapping.sql. Change: for source_kind = 'review', set
-- is_independent = false when a correction round containing the same sense started between the
-- review session's started_at and checked_at.
create or replace function private.apply_review_outcome(learner uuid, word_version uuid, source_kind text,
  source_key text, checked_at timestamptz, verdict text, pronunciation_status text, response_ms integer)
returns void language plpgsql security definer set search_path = ''
as $$
declare
  vocabulary public.word_versions%rowtype;
  previous public.learner_word_state%rowtype;
  settings public.review_settings%rowtype;
  word_level text;
  new_stage integer;
  new_due timestamptz;
  new_interval text;
  new_weak boolean;
  mastered timestamptz;
  observed_interval text;
  is_late_record boolean;
  is_independent boolean;
  session_key text;
begin
  select * into strict vocabulary from public.word_versions v where v.id = apply_review_outcome.word_version;
  insert into public.learner_word_state(student_id, sense_id, word_version_id)
    values (apply_review_outcome.learner, vocabulary.sense_id, apply_review_outcome.word_version)
    on conflict (student_id, sense_id) do nothing;
  select * into strict previous from public.learner_word_state s
    where s.student_id = apply_review_outcome.learner and s.sense_id = vocabulary.sense_id for update;
  if exists (
    select 1 from public.review_history h where h.student_id = apply_review_outcome.learner
      and h.source_kind = apply_review_outcome.source_kind and h.source_key = apply_review_outcome.source_key
  ) then return; end if;

  select * into strict settings from public.review_settings s where s.id;
  -- An explicit CEFR on the word wins; otherwise the administrator's course-level mapping;
  -- otherwise the Level value itself (a dictionary may already use CEFR levels).
  word_level := upper(coalesce(
    nullif(btrim(vocabulary.content->>'cefr'), ''),
    (select m.cefr from public.review_level_cefr m
      where m.level = lower(btrim(vocabulary.content->>'level'))),
    btrim(vocabulary.content->>'level')));
  new_stage := previous.stage;
  new_due := previous.next_due_at;
  new_interval := previous.next_interval;
  new_weak := previous.weak;
  mastered := previous.mastered_at;
  is_late_record := coalesce(previous.last_checked_at > apply_review_outcome.checked_at, false);
  -- Retake answers follow a correction round that revealed the answer (SPEC §5).
  is_independent := apply_review_outcome.source_kind <> 'retake';
  if is_independent and apply_review_outcome.source_kind = 'review' then
    session_key := split_part(apply_review_outcome.source_key, '/', 1);
    if session_key ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
      and exists (
        select 1
        from public.review_sessions rs
        join public.assignments a on a.student_id = apply_review_outcome.learner
        join public.assignment_followup_rounds r on r.assignment_id = a.id
        join public.assignment_followup_questions fq
          on fq.assignment_id = r.assignment_id
          and fq.round_number = r.round_number
          and fq.kind = 'correction'
        join public.assignment_items i
          on i.assignment_id = fq.assignment_id and i.position = fq.item_position
        join public.word_versions iv on iv.id = i.word_version_id
        where rs.id = session_key::uuid
          and iv.sense_id = vocabulary.sense_id
          and r.started_at >= rs.started_at
          and r.started_at <= apply_review_outcome.checked_at
      ) then
      is_independent := false;
    end if;
  end if;

  if not is_late_record then
    if apply_review_outcome.source_kind = 'review' and previous.next_due_at <= apply_review_outcome.checked_at then
      observed_interval := previous.next_interval;
    end if;

    if apply_review_outcome.verdict = 'incorrect' then
      new_stage := greatest(0, previous.stage - 1);
      new_due := apply_review_outcome.checked_at + make_interval(mins => settings.short_minutes);
      new_interval := '2h';
      new_weak := true;
      mastered := null;
    elsif apply_review_outcome.verdict = 'spelling' or apply_review_outcome.pronunciation_status = 'issue' then
      new_due := apply_review_outcome.checked_at + make_interval(mins => settings.short_minutes);
      new_interval := '2h';
      new_weak := true;
      mastered := null;
    elsif not is_independent then
      -- A corrected weak word returns a short interval after the correction; the stage and the
      -- weak flag stay until an independent review succeeds. Other words keep their schedule.
      if previous.weak then
        new_due := apply_review_outcome.checked_at + make_interval(mins => settings.short_minutes);
        new_interval := '2h';
        mastered := null;
      end if;
    elsif previous.last_checked_at is null then
      new_due := apply_review_outcome.checked_at + make_interval(mins => settings.short_minutes);
      new_interval := '2h';
    elsif observed_interval is not null then
      if previous.stage >= 3 and previous.next_interval in ('30d', '60d')
        and word_level in ('A1', 'A2', 'B1') then
        new_due := null;
        new_interval := null;
        mastered := apply_review_outcome.checked_at;
      else
        if previous.next_interval <> '2h' or previous.stage = 0 then
          new_stage := least(4, previous.stage + 1);
        end if;
        new_interval := (array['2d', '7d', '30d', '60d'])[new_stage];
        new_due := apply_review_outcome.checked_at + make_interval(days => (array[
          settings.day_two, settings.day_week, settings.day_month, settings.day_extended
        ])[new_stage]);
      end if;
      new_weak := false;
    end if;
  end if;

  update public.learner_word_state s set
    word_version_id = case when is_late_record then previous.word_version_id else apply_review_outcome.word_version end,
    stage = new_stage, next_due_at = new_due, next_interval = new_interval, weak = new_weak, mastered_at = mastered,
    independent_successes = previous.independent_successes
      + (is_independent and apply_review_outcome.verdict in ('correct', 'spelling'))::integer,
    spelling_errors = previous.spelling_errors + (apply_review_outcome.verdict = 'spelling')::integer,
    pronunciation_issues = previous.pronunciation_issues
      + coalesce((apply_review_outcome.pronunciation_status = 'issue')::integer, 0),
    last_checked_at = greatest(previous.last_checked_at, apply_review_outcome.checked_at)
  where s.student_id = apply_review_outcome.learner and s.sense_id = vocabulary.sense_id;

  insert into public.review_history(student_id, sense_id, word_version_id, source_kind, source_key,
    checked_at, verdict, pronunciation_status, response_ms, interval_key, stage_before, stage_after, due_before, due_after)
    values (apply_review_outcome.learner, vocabulary.sense_id, apply_review_outcome.word_version,
      apply_review_outcome.source_kind, apply_review_outcome.source_key, apply_review_outcome.checked_at,
      apply_review_outcome.verdict, apply_review_outcome.pronunciation_status, apply_review_outcome.response_ms,
      observed_interval, previous.stage, new_stage, previous.next_due_at, new_due);
end
$$;
revoke all on function private.apply_review_outcome(uuid, uuid, text, text, timestamptz, text, text, integer)
  from public, anon, authenticated;

-- ---------------------------------------------------------------------------------------------------
-- Bug 2: advance_assignment_followup schedules 2h remedial review from correction_write
-- ---------------------------------------------------------------------------------------------------
-- Copied from 20261207000900_spec12_answers_and_rate_limits.sql. Change: after correction_write,
-- push a weak word's next_due_at forward to now() + short_minutes without touching stage or counters.
create or replace function public.advance_assignment_followup(target uuid, round_number integer, question integer,
  step text, written text default null)
returns void language plpgsql security definer set search_path = ''
as $$
declare
  assignment public.assignments%rowtype;
  latest public.assignment_followup_rounds%rowtype;
  item public.assignment_followup_questions%rowtype;
  settings public.review_settings%rowtype;
  last_round integer;
  needs_break boolean;
  study_order integer[];
  test_order integer[];
  answer_normalized text;
  total integer;
  correct integer;
  issue_reason text;
  correction_due timestamptz;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;
  perform private.enforce_rate_limit('followup_step');
  select a.* into assignment
  from public.assignments a join public.assignment_checks c on c.assignment_id = a.id
  where a.id = advance_assignment_followup.target and a.student_id = auth.uid() and c.finished_at is not null
  for update of a;
  if not found then raise insufficient_privilege; end if;
  if advance_assignment_followup.step is null
    or advance_assignment_followup.step not in ('start_correction', 'resume_after_break', 'correction_write',
    'correction_next', 'start_retake', 'write', 'unavailable', 'next') then
    raise invalid_parameter_value;
  end if;
  if assignment.completed_at is not null then return; end if;

  select * into latest from public.assignment_followup_rounds r
    where r.assignment_id = advance_assignment_followup.target order by r.round_number desc limit 1;
  last_round := coalesce(latest.round_number, 0);

  if advance_assignment_followup.step in ('start_correction', 'resume_after_break') then
    needs_break := last_round > 0 and last_round % 2 = 0;
    if (latest.phase is not null and latest.phase <> 'finished')
      or advance_assignment_followup.round_number is distinct from last_round + 1
      or advance_assignment_followup.question is distinct from 0
      or needs_break <> (advance_assignment_followup.step = 'resume_after_break') then return; end if;
    select count(*), count(*) filter (where a.verdict in ('correct', 'spelling'))
      into total, correct from private.assignment_independent_answers(advance_assignment_followup.target, last_round) a;
    if correct >= (4 * total + 4) / 5 then return; end if;
    insert into public.assignment_followup_rounds(assignment_id, round_number, phase)
      values (advance_assignment_followup.target, last_round + 1, 'correction');
    insert into public.assignment_followup_questions(assignment_id, round_number, kind, question, item_position)
      select advance_assignment_followup.target, last_round + 1, 'correction', ordered.question, ordered.item_position
      from private.assignment_correction_order(advance_assignment_followup.target, last_round) ordered;
    return;
  end if;

  if latest.round_number is null or advance_assignment_followup.round_number is distinct from latest.round_number then
    return;
  end if;
  if advance_assignment_followup.step = 'start_retake' and latest.phase = 'retake_ready'
    and advance_assignment_followup.question = 0 then
    select array_agg(i.position order by i.position), array_agg(i.position order by random())
      into study_order, test_order from public.assignment_items i
      where i.assignment_id = advance_assignment_followup.target;
    if cardinality(test_order) > 1 and test_order = study_order then
      test_order := test_order[2:cardinality(test_order)] || test_order[1];
    end if;
    insert into public.assignment_followup_questions(assignment_id, round_number, kind, question, item_position)
      select advance_assignment_followup.target, last_round, 'retake', ordered.ordinality, ordered.position
      from unnest(test_order) with ordinality as ordered(position, ordinality);
    update public.assignment_followup_rounds r set phase = 'retake', current_question = 1
      where r.assignment_id = advance_assignment_followup.target and r.round_number = last_round;
    return;
  end if;

  if latest.phase not in ('correction', 'retake')
    or advance_assignment_followup.question is distinct from latest.current_question then return; end if;
  select * into item from public.assignment_followup_questions q
  where q.assignment_id = advance_assignment_followup.target and q.round_number = last_round
    and q.kind = latest.phase and q.question = latest.current_question;

  if item.answered_at is null and (
    (latest.phase = 'correction' and advance_assignment_followup.step = 'correction_write')
    or (latest.phase = 'retake' and advance_assignment_followup.step = 'write')
  ) then
    if advance_assignment_followup.written is null or length(advance_assignment_followup.written) > 250 then
      raise invalid_parameter_value;
    end if;
    answer_normalized := lower(regexp_replace(normalize(advance_assignment_followup.written),
      '^[[:space:]]+|[[:space:]]+$', '', 'g'));
    update public.assignment_followup_questions q
    set raw_answer = advance_assignment_followup.written, normalized_answer = answer_normalized,
      verdict = grade.verdict, grading_reason = grade.reason, answered_at = now()
    from public.assignment_items i
    cross join lateral private.grade_assignment_answer(i.word_version_id, answer_normalized) grade
    where i.assignment_id = q.assignment_id and i.position = q.item_position
      and q.assignment_id = advance_assignment_followup.target and q.round_number = last_round
      and q.kind = latest.phase and q.question = latest.current_question;

    if latest.phase = 'correction' then
      select * into strict settings from public.review_settings s where s.id;
      correction_due := now() + make_interval(mins => settings.short_minutes);
      update public.learner_word_state w
      set next_due_at = correction_due,
        next_interval = '2h',
        mastered_at = null
      from public.assignment_items i
      join public.word_versions v on v.id = i.word_version_id
      where i.assignment_id = advance_assignment_followup.target
        and i.position = item.item_position
        and w.student_id = assignment.student_id
        and w.sense_id = v.sense_id
        and w.weak
        and (w.next_due_at is null or w.next_due_at < correction_due);
    end if;
  elsif latest.phase = 'retake' and advance_assignment_followup.step = 'unavailable'
    and item.answered_at is not null and item.pronunciation_status is null then
    issue_reason := private.pronunciation_issue_reason(assignment.student_id, 'followup',
      advance_assignment_followup.target, last_round, latest.current_question);
    update public.assignment_followup_questions q
    set pronunciation_status = case when issue_reason is null then 'unavailable' else 'issue' end,
      pronunciation_reason = coalesce(issue_reason, 'provider_not_configured'),
      pronunciation_recorded_at = now()
    where q.assignment_id = advance_assignment_followup.target and q.round_number = last_round
      and q.kind = 'retake' and q.question = latest.current_question;
  elsif (latest.phase = 'correction' and advance_assignment_followup.step = 'correction_next'
      and item.answered_at is not null)
    or (latest.phase = 'retake' and advance_assignment_followup.step = 'next'
      and item.pronunciation_status is not null) then
    if exists (
      select 1 from public.assignment_followup_questions q
      where q.assignment_id = advance_assignment_followup.target and q.round_number = last_round
        and q.kind = latest.phase and q.question = latest.current_question + 1
    ) then
      update public.assignment_followup_rounds r set current_question = r.current_question + 1
        where r.assignment_id = advance_assignment_followup.target and r.round_number = last_round;
    elsif latest.phase = 'correction' then
      update public.assignment_followup_rounds r set phase = 'retake_ready'
        where r.assignment_id = advance_assignment_followup.target and r.round_number = last_round;
    else
      select count(*), count(*) filter (where a.verdict in ('correct', 'spelling'))
        into total, correct from private.assignment_independent_answers(advance_assignment_followup.target, last_round) a;
      update public.assignment_followup_rounds r set phase = 'finished', finished_at = now(), correct_count = correct
        where r.assignment_id = advance_assignment_followup.target and r.round_number = last_round;
      if correct >= (4 * total + 4) / 5 then
        update public.assignments a set completed_at = now()
          where a.id = advance_assignment_followup.target and a.completed_at is null;
      end if;
    end if;
  end if;
end
$$;

revoke all on function public.advance_assignment_followup(uuid, integer, integer, text, text)
  from public, anon, authenticated;
grant execute on function public.advance_assignment_followup(uuid, integer, integer, text, text) to authenticated;

-- ---------------------------------------------------------------------------------------------------
-- Bug 3: idempotent record_pronunciation_attempt with attempt_key
-- ---------------------------------------------------------------------------------------------------
drop function public.record_pronunciation_attempt(text, uuid, integer, integer, text, numeric, text,
  text, text, text, bigint);

-- Copied from 20261207000900_spec12_answers_and_rate_limits.sql. Change: added attempt_key uuid
-- parameter with per-question advisory lock and idempotent replay before signature verification.
create or replace function public.record_pronunciation_attempt(
  session_kind text,
  session_id uuid,
  round_number integer,
  question integer,
  status text,
  confidence numeric,
  reason text,
  provider text,
  model_version text,
  signature text default null,
  issued_at bigint default null,
  attempt_key uuid default null
)
returns jsonb language plpgsql security definer set search_path = ''
as $$
declare
  learner uuid := auth.uid();
  qrow record;
  replayed_row record;
  next_attempt integer;
  attempts_used integer;
  should_finalize boolean;
  final_reason text;
  received_at timestamptz;
  final_status text;
  replay_audio text;
  issue_reason text;
  expected_signature text;
  now_ms bigint;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;
  perform private.enforce_rate_limit('pronunciation_attempt');
  if record_pronunciation_attempt.session_kind is null
    or record_pronunciation_attempt.session_kind not in ('check', 'followup', 'review')
    or record_pronunciation_attempt.session_id is null
    or record_pronunciation_attempt.round_number is null or record_pronunciation_attempt.round_number < 0
    or record_pronunciation_attempt.question is null or record_pronunciation_attempt.question < 1
    or record_pronunciation_attempt.status is null
    or record_pronunciation_attempt.status not in ('correct', 'issue', 'unavailable')
    or (record_pronunciation_attempt.confidence is not null
      and (record_pronunciation_attempt.confidence < 0 or record_pronunciation_attempt.confidence > 1))
    or record_pronunciation_attempt.provider is null or length(trim(record_pronunciation_attempt.provider)) = 0
    or record_pronunciation_attempt.model_version is null
    or length(trim(record_pronunciation_attempt.model_version)) = 0 then
    raise invalid_parameter_value;
  end if;

  perform pg_advisory_xact_lock(hashtext(
    'pron:' || learner::text || ':' || record_pronunciation_attempt.session_kind || ':'
    || record_pronunciation_attempt.session_id::text || ':' || record_pronunciation_attempt.round_number::text
    || ':' || record_pronunciation_attempt.question::text
  ));

  if record_pronunciation_attempt.attempt_key is not null then
    select r.session_kind, r.session_id, r.round_number, r.question
    into replayed_row
    from public.pronunciation_results r
    where r.student_id = learner and r.attempt_key = record_pronunciation_attempt.attempt_key;

    if found then
      if replayed_row.session_kind is distinct from record_pronunciation_attempt.session_kind
        or replayed_row.session_id is distinct from record_pronunciation_attempt.session_id
        or replayed_row.round_number is distinct from record_pronunciation_attempt.round_number
        or replayed_row.question is distinct from record_pronunciation_attempt.question then
        raise invalid_parameter_value;
      end if;

      if record_pronunciation_attempt.session_kind = 'check' then
        select q.pronunciation_status into final_status
        from public.assignment_check_questions q
        where q.assignment_id = record_pronunciation_attempt.session_id
          and q.question = record_pronunciation_attempt.question;
      elsif record_pronunciation_attempt.session_kind = 'followup' then
        select q.pronunciation_status into final_status
        from public.assignment_followup_questions q
        where q.assignment_id = record_pronunciation_attempt.session_id
          and q.round_number = record_pronunciation_attempt.round_number
          and q.kind = 'retake' and q.question = record_pronunciation_attempt.question;
      else
        select q.pronunciation_status into final_status
        from public.review_session_questions q
        where q.session_id = record_pronunciation_attempt.session_id
          and q.question = record_pronunciation_attempt.question;
      end if;

      select count(*)::integer into attempts_used
      from public.pronunciation_results r
      where r.student_id = learner and r.session_kind = record_pronunciation_attempt.session_kind
        and r.session_id = record_pronunciation_attempt.session_id
        and r.round_number = record_pronunciation_attempt.round_number
        and r.question = record_pronunciation_attempt.question;

      replay_audio := null;
      if final_status is null then
        select lq.audio into replay_audio
        from private.lookup_pronunciation_question(learner, record_pronunciation_attempt.session_kind,
          record_pronunciation_attempt.session_id, record_pronunciation_attempt.round_number,
          record_pronunciation_attempt.question) lq;
      end if;

      return jsonb_build_object(
        'finalized', final_status is not null,
        'final_status', final_status,
        'attempts_used', attempts_used,
        'max_attempts', 4,
        'reference_audio', replay_audio,
        'replayed', true
      );
    end if;
  end if;

  select * into qrow
  from private.lookup_pronunciation_question(learner, record_pronunciation_attempt.session_kind,
    record_pronunciation_attempt.session_id, record_pronunciation_attempt.round_number,
    record_pronunciation_attempt.question);
  if not found then raise insufficient_privilege; end if;

  select coalesce(max(r.attempt_number), 0)::integer + 1 into next_attempt
  from public.pronunciation_results r
  where r.student_id = learner and r.session_kind = record_pronunciation_attempt.session_kind
    and r.session_id = record_pronunciation_attempt.session_id
    and r.round_number = record_pronunciation_attempt.round_number
    and r.question = record_pronunciation_attempt.question;

  if next_attempt > 4 then raise invalid_parameter_value; end if;

  -- Only the server can vouch for 'correct' and 'issue'; a signature sent with 'unavailable' is checked too.
  if record_pronunciation_attempt.status <> 'unavailable' or record_pronunciation_attempt.signature is not null then
    if record_pronunciation_attempt.signature is null or record_pronunciation_attempt.issued_at is null then
      raise exception using errcode = 'insufficient_privilege', message = 'pronunciation_signature_invalid';
    end if;
    expected_signature := private.pronunciation_attempt_signature(learner,
      record_pronunciation_attempt.session_kind, record_pronunciation_attempt.session_id,
      record_pronunciation_attempt.round_number, record_pronunciation_attempt.question, next_attempt,
      record_pronunciation_attempt.status, record_pronunciation_attempt.confidence,
      record_pronunciation_attempt.reason, record_pronunciation_attempt.provider,
      record_pronunciation_attempt.model_version, record_pronunciation_attempt.issued_at);
    if lower(record_pronunciation_attempt.signature) is distinct from expected_signature then
      raise exception using errcode = 'insufficient_privilege', message = 'pronunciation_signature_invalid';
    end if;
    now_ms := (extract(epoch from clock_timestamp()) * 1000)::bigint;
    if record_pronunciation_attempt.issued_at < now_ms - 5 * 60 * 1000
      or record_pronunciation_attempt.issued_at > now_ms + 30 * 1000 then
      raise exception using errcode = 'insufficient_privilege', message = 'pronunciation_signature_expired';
    end if;
  end if;

  insert into public.pronunciation_results (
    student_id, session_kind, session_id, round_number, question, attempt_number,
    status, confidence, reason, provider, model_version, attempt_key
  ) values (
    learner, record_pronunciation_attempt.session_kind, record_pronunciation_attempt.session_id,
    record_pronunciation_attempt.round_number, record_pronunciation_attempt.question, next_attempt,
    record_pronunciation_attempt.status, record_pronunciation_attempt.confidence,
    nullif(trim(record_pronunciation_attempt.reason), ''), trim(record_pronunciation_attempt.provider),
    trim(record_pronunciation_attempt.model_version), record_pronunciation_attempt.attempt_key
  );

  should_finalize := record_pronunciation_attempt.status in ('correct', 'unavailable') or next_attempt >= 4;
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
      else coalesce(nullif(trim(record_pronunciation_attempt.reason), ''),
        case when record_pronunciation_attempt.status = 'issue' then 'pronunciation_issue'
          else 'provider_unavailable' end)
    end;
    received_at := clock_timestamp();

    if record_pronunciation_attempt.session_kind = 'check' then
      update public.assignment_check_questions q
      set pronunciation_status = final_status, pronunciation_reason = final_reason,
        pronunciation_recorded_at = received_at
      where q.assignment_id = record_pronunciation_attempt.session_id
        and q.question = record_pronunciation_attempt.question;
    elsif record_pronunciation_attempt.session_kind = 'followup' then
      update public.assignment_followup_questions q
      set pronunciation_status = final_status, pronunciation_reason = final_reason,
        pronunciation_recorded_at = received_at
      where q.assignment_id = record_pronunciation_attempt.session_id
        and q.round_number = record_pronunciation_attempt.round_number
        and q.kind = 'retake' and q.question = record_pronunciation_attempt.question;
    else
      perform private.apply_review_outcome(learner, qrow.word_version_id, 'review',
        record_pronunciation_attempt.session_id::text || '/' || record_pronunciation_attempt.question,
        received_at, qrow.verdict, final_status, qrow.response_ms);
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

revoke all on function public.record_pronunciation_attempt(text, uuid, integer, integer, text, numeric, text,
  text, text, text, bigint, uuid) from public, anon, authenticated;
grant execute on function public.record_pronunciation_attempt(text, uuid, integer, integer, text, numeric, text,
  text, text, text, bigint, uuid) to authenticated;

-- ---------------------------------------------------------------------------------------------------
-- Bug 4: build_daily_parent_notifications picks manager phone per student
-- ---------------------------------------------------------------------------------------------------
-- Copied from 20261207001100_telegram_digest_worker.sql. Change: select manager phone per student
-- that produced lines (direct manager first, then group manager, deterministic order); list one
-- footer line per student when phones differ.
create or replace function public.build_daily_parent_notifications(target_date date default null)
returns integer language plpgsql security definer set search_path = ''
as $$
declare
  report_day date := coalesce(target_date, (now() at time zone 'Asia/Tashkent')::date);
  report_day_start timestamptz := report_day::timestamp at time zone 'Asia/Tashkent';
  fallback_phone text;
  last_end timestamptz;
  send_time time;
  window_end timestamptz;
  window_start timestamptz;
  footer text;
  max_chars constant integer := 4000;
  digest_line text;
  kept integer;
  inserted_count integer := 0;
  guardian_rec record;
  student_rec record;
  assignment_rec record;
  review_debt_count integer;
  lines text[];
  student_had_lines boolean;
  student_phone text;
  contact_names text[];
  contact_phones text[];
  distinct_phone_count integer;
  idx integer;
  body text;
  dedup text;
  row_inserted integer;
begin
  if auth.role() is distinct from 'service_role' and not private.has_role('admin') then raise insufficient_privilege; end if;
  if not isfinite(report_day) then raise invalid_parameter_value; end if;

  select s.default_manager_phone, make_time(s.send_hour, s.send_minute, 0), s.last_window_end
  into fallback_phone, send_time, last_end
  from public.notification_settings s where s.singleton
  for update;
  window_end := (report_day + send_time) at time zone 'Asia/Tashkent';
  -- Continue from the previous digest's window. A rerun for the same or an earlier day (last_end is not
  -- before window_end) uses the plain one-day window; the dedup key keeps reruns idempotent anyway.
  window_start := case
    when last_end is not null and last_end < window_end then greatest(last_end, window_end - interval '7 days')
    else window_end - interval '1 day'
  end;

  for guardian_rec in
    select g.id, g.telegram_chat_id
    from public.guardians g
    where g.telegram_chat_id is not null and g.telegram_chat_id > 0
      and exists (
        select 1 from public.guardian_links gl
        join public.profiles p on p.id = gl.student_id
        join public.user_roles r on r.user_id = p.id and r.role = 'student'
        where gl.guardian_id = g.id and gl.linked_at is not null and p.active
      )
    order by g.id
  loop
    lines := array[]::text[];
    contact_names := array[]::text[];
    contact_phones := array[]::text[];

    for student_rec in
      select p.id, p.display_name
      from public.guardian_links gl
      join public.profiles p on p.id = gl.student_id
      join public.user_roles r on r.user_id = p.id and r.role = 'student'
      where gl.guardian_id = guardian_rec.id and gl.linked_at is not null and p.active
      order by p.display_name, p.id
    loop
      student_had_lines := false;

      for assignment_rec in
        select a.assigned_on, a.deadline_at, a.completed_at,
          coalesce(
            latest.correct_count,
            case when c.finished_at is not null then first_score.correct_count else answered.correct_count end,
            0
          ) as correct_count,
          (select count(*)::integer from public.assignment_items i where i.assignment_id = a.id) as total_count
        from public.assignments a
        left join public.assignment_checks c on c.assignment_id = a.id
        left join lateral (
          select r.correct_count from public.assignment_followup_rounds r
          where r.assignment_id = a.id and r.finished_at is not null
          order by r.round_number desc limit 1
        ) latest on true
        left join lateral (
          select count(*) filter (where q.verdict in ('correct', 'spelling'))::integer as correct_count
          from public.assignment_check_questions q where q.assignment_id = a.id
        ) first_score on true
        left join lateral (
          select count(*) filter (where q.answered_at is not null and q.verdict in ('correct', 'spelling'))::integer as correct_count
          from public.assignment_check_questions q where q.assignment_id = a.id
        ) answered on true
        where a.student_id = student_rec.id
          and a.assigned_on <= report_day
          and (
            (a.completed_at is null and a.deadline_at <= now())
            or (a.completed_at is not null and a.completed_at >= a.deadline_at
              and a.completed_at >= window_start and a.completed_at < window_end)
          )
        order by a.assigned_on, a.id
      loop
        student_had_lines := true;
        if assignment_rec.completed_at is null then
          lines := array_append(
            lines,
            'Stanford: ' || student_rec.display_name || ' не завершил задание по Vocabulary за '
              || to_char(assignment_rec.assigned_on, 'DD.MM.YYYY')
              || '. Выполнено: ' || assignment_rec.correct_count || ' из ' || assignment_rec.total_count
              || ' слов. Статус: не закрыто.'
          );
        else
          lines := array_append(
            lines,
            'Stanford: ' || student_rec.display_name || ' завершил задание по Vocabulary за '
              || to_char(assignment_rec.assigned_on, 'DD.MM.YYYY')
              || ' с опозданием. Статус: закрыто.'
          );
        end if;
      end loop;

      select count(*)::integer into review_debt_count
      from public.learner_word_state w
      where w.student_id = student_rec.id
        and w.next_due_at < report_day_start
        and exists (
          select 1 from public.assignments a
          join public.assignment_items i on i.assignment_id = a.id
          where a.student_id = student_rec.id and i.word_version_id = w.word_version_id
        );

      if review_debt_count > 0 then
        student_had_lines := true;
        lines := array_append(
          lines,
          student_rec.display_name || ': повторение — ' || review_debt_count || ' слов с пропущенным сроком.'
        );
      end if;

      if student_had_lines then
        select nullif(btrim(mp.contact_phone), '') into student_phone
        from (
          select 0 as priority, ms.manager_id as id
          from public.manager_students ms
          where ms.student_id = student_rec.id
          union all
          select 1 as priority, grp.manager_id as id
          from public.enrollments e
          join public.groups grp on grp.id = e.group_id
          where e.student_id = student_rec.id and e.withdrawn_at is null and grp.manager_id is not null
        ) m
        join public.profiles mp on mp.id = m.id
        where nullif(btrim(mp.contact_phone), '') is not null
        order by m.priority, m.id
        limit 1;

        contact_names := array_append(contact_names, student_rec.display_name);
        contact_phones := array_append(contact_phones, left(coalesce(student_phone, fallback_phone, ''), 100));
      end if;
    end loop;

    if coalesce(array_length(lines, 1), 0) > 0 then
      select count(distinct p)::integer into distinct_phone_count
      from unnest(contact_phones) as p;

      if distinct_phone_count <= 1 then
        footer := E'\nПо вопросам: ' || coalesce(contact_phones[1], left(coalesce(fallback_phone, ''), 100));
      else
        footer := '';
        for idx in 1..array_length(contact_names, 1) loop
          footer := footer || E'\nПо вопросам о ' || contact_names[idx] || ': ' || contact_phones[idx];
        end loop;
      end if;

      body := '';
      kept := 0;
      foreach digest_line in array lines loop
        -- Reserve room for the footer and the "and N more" line.
        exit when char_length(body) + char_length(digest_line) + char_length(footer) + 120 > max_chars;
        body := body || case when kept > 0 then E'\n' else '' end || digest_line;
        kept := kept + 1;
      end loop;
      if kept < array_length(lines, 1) then
        body := body || case when kept > 0 then E'\n' else '' end
          || 'И ещё ' || (array_length(lines, 1) - kept) || ' уведомл. Подробности — у менеджера.';
      end if;
      body := body || footer;
      dedup := 'daily_digest:' || guardian_rec.id::text || ':' || to_char(report_day, 'YYYY-MM-DD');

      insert into public.notifications (guardian_id, report_date, channel, dedup_key, status, message_text)
      values (guardian_rec.id, report_day, 'telegram', dedup, 'pending', body)
      on conflict (dedup_key) do nothing;

      get diagnostics row_inserted = row_count;
      inserted_count := inserted_count + row_inserted;
    end if;
  end loop;

  update public.notification_settings s
  set last_window_end = greatest(coalesce(s.last_window_end, window_end), window_end)
  where s.singleton;

  return inserted_count;
end
$$;

revoke all on function public.build_daily_parent_notifications(date) from public, anon, authenticated;
grant execute on function public.build_daily_parent_notifications(date) to authenticated;

-- ---------------------------------------------------------------------------------------------------
-- Bug 5: create_guardian_link_code reuses unconfirmed rows and supports existing_guardian
-- ---------------------------------------------------------------------------------------------------
drop function public.create_guardian_link_code(uuid, text, text);

-- Copied from 20261206001300_parent_notifications.sql. Change: added existing_guardian parameter to
-- link a second child to an already-linked guardian; when creating a new code without existing_guardian,
-- reuse an existing unconfirmed placeholder guardian for the same student instead of inserting duplicates.
create or replace function public.create_guardian_link_code(
  target_student uuid,
  guardian_name text,
  guardian_phone text default null,
  existing_guardian uuid default null
)
returns jsonb language plpgsql security definer set search_path = ''
as $$
declare
  actor uuid := auth.uid();
  is_admin boolean := private.has_role('admin');
  is_manager boolean := private.has_role('manager');
  clean_name text := btrim(coalesce(create_guardian_link_code.guardian_name, ''));
  clean_phone text := nullif(btrim(coalesce(create_guardian_link_code.guardian_phone, '')), '');
  new_guardian uuid;
  existing_link record;
  generated_code text := upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 12));
  expires timestamptz := now() + interval '72 hours';
begin
  if not is_admin and not is_manager then raise insufficient_privilege; end if;
  if create_guardian_link_code.target_student is null then
    raise invalid_parameter_value;
  end if;

  if not exists (
    select 1 from public.profiles p
    join public.user_roles r on r.user_id = p.id and r.role = 'student'
    where p.id = create_guardian_link_code.target_student and p.active
  ) then
    raise invalid_parameter_value;
  end if;

  if not is_admin then
    if not exists (
      select 1 from public.manager_students ms
      where ms.manager_id = actor and ms.student_id = create_guardian_link_code.target_student
    ) and not exists (
      select 1 from public.enrollments e
      join public.groups g on g.id = e.group_id
      where g.manager_id = actor
        and e.student_id = create_guardian_link_code.target_student
        and e.withdrawn_at is null
    ) then
      raise insufficient_privilege;
    end if;
  end if;

  if create_guardian_link_code.existing_guardian is not null then
    if not exists (
      select 1 from public.guardian_links gl
      where gl.guardian_id = create_guardian_link_code.existing_guardian
        and gl.linked_at is not null
        and (
          is_admin
          or exists (
            select 1 from public.manager_students ms
            where ms.manager_id = actor and ms.student_id = gl.student_id
          )
          or exists (
            select 1 from public.enrollments e
            join public.groups g on g.id = e.group_id
            where g.manager_id = actor and e.student_id = gl.student_id and e.withdrawn_at is null
          )
        )
    ) then
      raise insufficient_privilege;
    end if;

    select gl.id, gl.linked_at into existing_link
    from public.guardian_links gl
    where gl.guardian_id = create_guardian_link_code.existing_guardian
      and gl.student_id = create_guardian_link_code.target_student
    for update;

    if found then
      if existing_link.linked_at is not null then
        raise invalid_parameter_value using message = 'guardian_already_linked';
      end if;
      update public.guardian_links gl
      set link_code = generated_code,
        link_code_expires_at = expires
      where gl.id = existing_link.id;
    else
      insert into public.guardian_links (guardian_id, student_id, link_code, link_code_expires_at)
      values (create_guardian_link_code.existing_guardian, create_guardian_link_code.target_student,
        generated_code, expires);
    end if;

    return jsonb_build_object(
      'guardian_id', create_guardian_link_code.existing_guardian,
      'link_code', generated_code,
      'expires_at', expires
    );
  end if;

  if length(clean_name) < 1 or length(clean_name) > 120 then
    raise invalid_parameter_value;
  end if;

  select gl.id, gl.guardian_id into existing_link
  from public.guardian_links gl
  join public.guardians g on g.id = gl.guardian_id
  where gl.student_id = create_guardian_link_code.target_student
    and gl.linked_at is null
    and g.telegram_chat_id is null
  order by gl.created_at desc, gl.id desc
  limit 1
  for update of gl, g;

  if found then
    new_guardian := existing_link.guardian_id;
    update public.guardians g
    set display_name = clean_name,
      contact_phone = clean_phone
    where g.id = new_guardian;

    update public.guardian_links gl
    set link_code = generated_code,
      link_code_expires_at = expires
    where gl.id = existing_link.id;
  else
    insert into public.guardians (display_name, contact_phone)
    values (clean_name, clean_phone)
    returning id into new_guardian;

    insert into public.guardian_links (guardian_id, student_id, link_code, link_code_expires_at)
    values (new_guardian, create_guardian_link_code.target_student, generated_code, expires);
  end if;

  return jsonb_build_object(
    'guardian_id', new_guardian,
    'link_code', generated_code,
    'expires_at', expires
  );
end
$$;

revoke all on function public.create_guardian_link_code(uuid, text, text, uuid) from public, anon, authenticated;
grant execute on function public.create_guardian_link_code(uuid, text, text, uuid) to authenticated;

-- ---------------------------------------------------------------------------------------------------
-- Bug 6: manager_dashboard returns guardian contacts and link status
-- ---------------------------------------------------------------------------------------------------
-- Copied from 20261206001300_parent_notifications.sql. Change: added 'guardians' array for visible
-- students with contact details and link status.
create or replace function public.manager_dashboard(closed_from date default null, closed_to date default null)
returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
declare
  manager uuid := auth.uid();
  today date := (now() at time zone 'Asia/Tashkent')::date;
  through_day date := coalesce(manager_dashboard.closed_to, today);
  from_day date := coalesce(manager_dashboard.closed_from, through_day - 29);
  today_start timestamptz := today::timestamp at time zone 'Asia/Tashkent';
begin
  if not private.has_role('manager') then raise insufficient_privilege; end if;
  if not isfinite(from_day) or not isfinite(through_day) or from_day > through_day then
    raise invalid_parameter_value using message = 'Invalid completion period';
  end if;

  return (
    with direct_students as (
      select ms.student_id from public.manager_students ms where ms.manager_id = manager
    ), managed_enrollments as (
      select e.student_id, e.group_id from public.enrollments e
      join public.groups g on g.id = e.group_id
      where g.manager_id = manager and e.withdrawn_at is null
    ), visible_students as (
      select p.id, p.display_name as name from public.profiles p
      join public.user_roles r on r.user_id = p.id and r.role = 'student'
      where p.active and (
        p.id in (select d.student_id from direct_students d)
        or p.id in (select e.student_id from managed_enrollments e)
      )
    ), scoped_assignments as (
      select a.* from public.assignments a
      join visible_students s on s.id = a.student_id
      where a.assigned_on <= today and (
        a.student_id in (select d.student_id from direct_students d)
        or exists (
          select 1 from managed_enrollments e where e.student_id = a.student_id and e.group_id = a.group_id
        )
      )
    ), report_assignments as (
      select a.id, a.student_id, a.group_id, g.name as group_name, a.assigned_on as date,
        a.study_day, a.deadline_at, a.completed_at,
        case
          when a.completed_at >= a.deadline_at then 'late'
          when a.completed_at is not null then 'completed'
          when a.deadline_at <= now() then 'overdue'
          else 'pending'
        end as status
      from scoped_assignments a join public.groups g on g.id = a.group_id
      where a.completed_at is null
        or (a.completed_at at time zone 'Asia/Tashkent')::date between from_day and through_day
    ), report_scores as (
      select a.*,
        coalesce(latest.correct_count, first_score.correct_count) as correct,
        (select count(*) from public.assignment_items i where i.assignment_id = a.id) as total,
        case when latest.correct_count is not null or c.finished_at is not null then 'graded'
          when c.assignment_id is not null then 'in_progress'
          else 'not_started' end as assessment_state
      from report_assignments a
      left join public.assignment_checks c on c.assignment_id = a.id
      left join lateral (
        select r.correct_count from public.assignment_followup_rounds r
        where r.assignment_id = a.id and r.finished_at is not null
        order by r.round_number desc limit 1
      ) latest on true
      left join lateral (
        select count(*) filter (where q.verdict in ('correct', 'spelling')) as correct_count
        from public.assignment_check_questions q
        where q.assignment_id = a.id
      ) first_score on latest.correct_count is null and c.finished_at is not null
    ), review_debt as (
      select w.student_id, count(*) as overdue
      from public.learner_word_state w join visible_students s on s.id = w.student_id
      where w.next_due_at < today_start and exists (
        select 1 from scoped_assignments a
        join public.assignment_items i on i.assignment_id = a.id
        where a.student_id = w.student_id and i.word_version_id = w.word_version_id
      )
      group by w.student_id
    ), student_totals as (
      select s.id, s.name,
        count(a.id) filter (where a.status = 'overdue') as overdue,
        count(a.id) filter (where a.status = 'pending') as pending,
        count(a.id) filter (where a.status = 'late') as late,
        coalesce(r.overdue, 0) as review_overdue
      from visible_students s left join report_assignments a on a.student_id = s.id
      left join review_debt r on r.student_id = s.id
      group by s.id, s.name, r.overdue
    ), unlinked as (
      select s.id, s.name
      from visible_students s
      where not exists (
        select 1 from public.guardian_links gl
        join public.guardians g on g.id = gl.guardian_id
        where gl.student_id = s.id and gl.linked_at is not null and g.telegram_chat_id is not null
      )
    ), visible_guardians as (
      select g.id as guardian_id, g.display_name as name, g.contact_phone as phone,
        s.id as student_id, s.name as student_name,
        (gl.linked_at is not null) as linked,
        (g.telegram_chat_id is not null) as telegram,
        gl.link_code_expires_at as code_expires_at
      from public.guardian_links gl
      join public.guardians g on g.id = gl.guardian_id
      join visible_students s on s.id = gl.student_id
    ), visible_notifications as (
      select n.id, g.display_name as guardian_name, g.contact_phone as guardian_phone,
        n.report_date, n.status, n.attempt_count, n.last_error, n.sent_at, n.created_at
      from public.notifications n
      join public.guardians g on g.id = n.guardian_id
      where exists (
        select 1 from public.guardian_links gl
        join visible_students s on s.id = gl.student_id
        where gl.guardian_id = g.id and gl.linked_at is not null
      )
      order by n.report_date desc, n.created_at desc
      limit 30
    )
    select jsonb_build_object(
      'today', today,
      'closed_from', from_day,
      'closed_to', through_day,
      'students', coalesce((select jsonb_agg(to_jsonb(s) order by s.name, s.id) from student_totals s), '[]'::jsonb),
      'assignments', coalesce((select jsonb_agg(to_jsonb(a) order by a.date desc, a.group_name, a.id)
        from report_scores a), '[]'::jsonb),
      'unlinked_students', coalesce((select jsonb_agg(to_jsonb(u) order by u.name, u.id) from unlinked u), '[]'::jsonb),
      'guardians', coalesce((select jsonb_agg(to_jsonb(vg) order by vg.student_name, vg.name, vg.guardian_id)
        from visible_guardians vg), '[]'::jsonb),
      'notifications', coalesce((select jsonb_agg(to_jsonb(n)) from visible_notifications n), '[]'::jsonb)
    )
  );
end
$$;

revoke all on function public.manager_dashboard(date, date) from public, anon, authenticated;
grant execute on function public.manager_dashboard(date, date) to authenticated;
