-- Owner decision (§7.3): an incorrect answer during a retake does not lower the stage a second time;
-- the stage was already lowered on the missed check. The word stays weak and gets a fresh 2h deadline.
-- Copied from 20261209000200_audit_open_fixes.sql. Change: guard stage decrement with source_kind <> 'retake'.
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
      if apply_review_outcome.source_kind <> 'retake' then
        new_stage := greatest(0, previous.stage - 1);
      end if;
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
