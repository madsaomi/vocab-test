-- SPEC §7 p.4: Mastered applies to A1, A2 and B1 words, and the level is taken from the word's
-- dictionary entry. SPEC §17: until the Beginner dictionary is approved, configurable values are used.
-- An administrator maps course levels (the template's Level column, e.g. Beginner) to CEFR. There is
-- no default mapping: with an empty mapping the behaviour is unchanged. An explicit CEFR on the word
-- always wins. Keys are stored trimmed and lower-cased so lookups ignore case and outer spaces.
create table public.review_level_cefr (
  level text primary key check (level = lower(btrim(level)) and length(level) between 1 and 60),
  cefr text not null check (cefr in ('A1', 'A2', 'B1', 'B2', 'C1', 'C2'))
);
alter table public.review_level_cefr enable row level security;
revoke all on public.review_level_cefr from public, anon, authenticated;
create trigger audit_change after insert or update or delete on public.review_level_cefr
  for each row execute function private.audit_change();

create function public.get_review_level_mapping() returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
begin
  if not private.has_role('admin') then raise insufficient_privilege; end if;
  return coalesce((select jsonb_agg(jsonb_build_object('level', m.level, 'cefr', m.cefr) order by m.level)
    from public.review_level_cefr m), '[]'::jsonb);
end
$$;

-- Replaces the whole mapping with the given array of {"level": text, "cefr": text}.
create function public.update_review_level_mapping(mapping jsonb) returns void
language plpgsql security definer set search_path = ''
as $$
begin
  if not private.has_role('admin') then raise insufficient_privilege; end if;
  if update_review_level_mapping.mapping is null
    or jsonb_typeof(update_review_level_mapping.mapping) <> 'array'
    or exists (
      select 1 from jsonb_array_elements(update_review_level_mapping.mapping) e(item)
      where jsonb_typeof(e.item) <> 'object'
        or jsonb_typeof(e.item->'level') is distinct from 'string'
        or jsonb_typeof(e.item->'cefr') is distinct from 'string'
        or length(btrim(e.item->>'level')) not between 1 and 60
        or upper(btrim(e.item->>'cefr')) not in ('A1', 'A2', 'B1', 'B2', 'C1', 'C2'))
    or (select count(*) <> count(distinct lower(btrim(e.item->>'level')))
      from jsonb_array_elements(update_review_level_mapping.mapping) e(item)) then
    raise exception 'Invalid level mapping' using errcode = 'invalid_parameter_value';
  end if;
  delete from public.review_level_cefr m
    where not exists (
      select 1 from jsonb_array_elements(update_review_level_mapping.mapping) e(item)
      where lower(btrim(e.item->>'level')) = m.level);
  insert into public.review_level_cefr(level, cefr)
    select lower(btrim(e.item->>'level')), upper(btrim(e.item->>'cefr'))
    from jsonb_array_elements(update_review_level_mapping.mapping) e(item)
    on conflict (level) do update set cefr = excluded.cefr
      where public.review_level_cefr.cefr is distinct from excluded.cefr;
end
$$;
revoke all on function public.get_review_level_mapping(), public.update_review_level_mapping(jsonb)
  from public, anon, authenticated;
grant execute on function public.get_review_level_mapping(), public.update_review_level_mapping(jsonb)
  to authenticated;

-- Same as 20261207000300_review_after_correction.sql except for the word_level lookup.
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
