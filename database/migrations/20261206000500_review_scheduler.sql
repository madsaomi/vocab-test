create table public.review_settings (
  id boolean primary key default true check (id),
  session_limit integer not null default 25 check (session_limit between 1 and 100),
  short_minutes integer not null default 120 check (short_minutes between 1 and 1439),
  day_two integer not null default 2 check (day_two >= 1),
  day_week integer not null default 7,
  day_month integer not null default 30,
  day_extended integer not null default 60 check (day_extended <= 365),
  check (day_two < day_week and day_week < day_month and day_month < day_extended)
);
insert into public.review_settings default values;

create table public.learner_word_state (
  student_id uuid not null references public.profiles(id),
  sense_id uuid not null references public.word_senses(id),
  word_version_id uuid not null references public.word_versions(id),
  stage integer not null default 0 check (stage between 0 and 4),
  next_due_at timestamptz,
  next_interval text check (next_interval in ('2h', '2d', '7d', '30d', '60d')),
  weak boolean not null default false,
  independent_successes integer not null default 0,
  spelling_errors integer not null default 0,
  pronunciation_issues integer not null default 0,
  last_checked_at timestamptz,
  mastered_at timestamptz,
  check ((next_due_at is null) = (next_interval is null)),
  check (mastered_at is null or next_due_at is null),
  primary key (student_id, sense_id)
);
create index on public.learner_word_state(student_id, next_due_at) where next_due_at is not null;

create table public.review_history (
  student_id uuid not null references public.profiles(id),
  sense_id uuid not null references public.word_senses(id),
  word_version_id uuid not null references public.word_versions(id),
  source_kind text not null check (source_kind in ('initial', 'retake', 'review')),
  source_key text not null,
  checked_at timestamptz not null,
  verdict text not null check (verdict in ('correct', 'spelling', 'incorrect')),
  pronunciation_status text,
  response_ms integer check (response_ms >= 0),
  interval_key text check (interval_key in ('2h', '2d', '7d', '30d', '60d')),
  stage_before integer not null,
  stage_after integer not null,
  due_before timestamptz,
  due_after timestamptz,
  primary key (student_id, source_kind, source_key)
);
create index on public.review_history(student_id, interval_key) where source_kind = 'review';

alter table public.review_settings enable row level security;
alter table public.learner_word_state enable row level security;
alter table public.review_history enable row level security;
revoke all on public.review_settings, public.learner_word_state, public.review_history from public, anon, authenticated;

create function public.get_review_settings() returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
begin
  if not private.has_role('admin') then raise insufficient_privilege; end if;
  return (select to_jsonb(s) - 'id' from public.review_settings s where s.id);
end
$$;

create function public.update_review_settings(session_limit integer, short_minutes integer, day_two integer,
  day_week integer, day_month integer, day_extended integer)
returns void language plpgsql security definer set search_path = ''
as $$
begin
  if not private.has_role('admin') then raise insufficient_privilege; end if;
  update public.review_settings s set
    session_limit = update_review_settings.session_limit,
    short_minutes = update_review_settings.short_minutes,
    day_two = update_review_settings.day_two,
    day_week = update_review_settings.day_week,
    day_month = update_review_settings.day_month,
    day_extended = update_review_settings.day_extended
  where s.id;
end
$$;
create trigger audit_change after update on public.review_settings
  for each row execute function private.audit_change();
revoke all on function public.get_review_settings(),
  public.update_review_settings(integer, integer, integer, integer, integer, integer) from public, anon, authenticated;
grant execute on function public.get_review_settings(),
  public.update_review_settings(integer, integer, integer, integer, integer, integer) to authenticated;

-- The stage is the next full checkpoint. A remedial 2h visit can be due earlier
-- than that checkpoint and uses its own interval key for retention statistics.
create function private.apply_review_outcome(learner uuid, word_version uuid, source_kind text, source_key text,
  checked_at timestamptz, verdict text, pronunciation_status text, response_ms integer)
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
begin
  select * into strict vocabulary from public.word_versions v where v.id = word_version;
  insert into public.learner_word_state(student_id, sense_id, word_version_id)
    values (learner, vocabulary.sense_id, word_version)
    on conflict (student_id, sense_id) do nothing;
  select * into strict previous from public.learner_word_state s
    where s.student_id = learner and s.sense_id = vocabulary.sense_id for update;
  if exists (
    select 1 from public.review_history h where h.student_id = learner
      and h.source_kind = apply_review_outcome.source_kind and h.source_key = apply_review_outcome.source_key
  ) then return; end if;

  select * into strict settings from public.review_settings s where s.id;
  word_level := upper(coalesce(nullif(btrim(vocabulary.content->>'cefr'), ''), btrim(vocabulary.content->>'level')));
  new_stage := previous.stage;
  new_due := previous.next_due_at;
  new_interval := previous.next_interval;
  new_weak := previous.weak;
  mastered := previous.mastered_at;
  is_late_record := coalesce(previous.last_checked_at > checked_at, false);

  if not is_late_record then
    if source_kind = 'review' and previous.next_due_at <= checked_at then
      observed_interval := previous.next_interval;
    end if;

    if verdict = 'incorrect' then
      new_stage := greatest(0, previous.stage - 1);
      new_due := checked_at + make_interval(mins => settings.short_minutes);
      new_interval := '2h';
      new_weak := true;
      mastered := null;
    elsif verdict = 'spelling' or pronunciation_status = 'issue' then
      new_due := checked_at + make_interval(mins => settings.short_minutes);
      new_interval := '2h';
      new_weak := true;
      mastered := null;
    elsif previous.last_checked_at is null then
      new_due := checked_at + make_interval(mins => settings.short_minutes);
      new_interval := '2h';
    elsif observed_interval is not null then
      if previous.stage >= 3 and previous.next_interval in ('30d', '60d')
        and word_level in ('A1', 'A2', 'B1') then
        new_due := null;
        new_interval := null;
        mastered := checked_at;
      else
        if previous.next_interval <> '2h' or previous.stage = 0 then
          new_stage := least(4, previous.stage + 1);
        end if;
        new_interval := (array['2d', '7d', '30d', '60d'])[new_stage];
        new_due := checked_at + make_interval(days => (array[
          settings.day_two, settings.day_week, settings.day_month, settings.day_extended
        ])[new_stage]);
      end if;
      new_weak := false;
    end if;
  end if;

  update public.learner_word_state s set
    word_version_id = case when is_late_record then previous.word_version_id else word_version end,
    stage = new_stage, next_due_at = new_due, next_interval = new_interval, weak = new_weak, mastered_at = mastered,
    independent_successes = previous.independent_successes + (verdict in ('correct', 'spelling'))::integer,
    spelling_errors = previous.spelling_errors + (verdict = 'spelling')::integer,
    pronunciation_issues = previous.pronunciation_issues + coalesce((pronunciation_status = 'issue')::integer, 0),
    last_checked_at = greatest(previous.last_checked_at, checked_at)
  where s.student_id = learner and s.sense_id = vocabulary.sense_id;

  insert into public.review_history(student_id, sense_id, word_version_id, source_kind, source_key,
    checked_at, verdict, pronunciation_status, response_ms, interval_key, stage_before, stage_after, due_before, due_after)
    values (learner, vocabulary.sense_id, word_version, source_kind, source_key, checked_at, verdict,
      pronunciation_status, response_ms, observed_interval, previous.stage, new_stage, previous.next_due_at, new_due);
end
$$;
revoke all on function private.apply_review_outcome(uuid, uuid, text, text, timestamptz, text, text, integer)
  from public, anon, authenticated;

create function private.record_assignment_review_outcome() returns trigger
language plpgsql set search_path = '' as $$
declare
  learner uuid;
  version uuid;
  source text;
  event_key text;
begin
  if old.pronunciation_status is not null or new.pronunciation_status is null then return new; end if;
  if tg_table_name = 'assignment_check_questions' then
    source := 'initial';
    event_key := new.assignment_id::text || ':' || new.question;
  else
    if new.kind <> 'retake' then return new; end if;
    source := 'retake';
    event_key := new.assignment_id::text || ':' || new.round_number || ':' || new.question;
  end if;
  select a.student_id, i.word_version_id into strict learner, version
    from public.assignments a join public.assignment_items i on i.assignment_id = a.id
    where a.id = new.assignment_id and i.position = new.item_position;
  perform private.apply_review_outcome(learner, version, source, event_key,
    new.pronunciation_recorded_at, new.verdict, new.pronunciation_status, null);
  return new;
end
$$;
revoke all on function private.record_assignment_review_outcome() from public, anon, authenticated;

-- Seed progress from completed responses already captured before this migration.
do $$
declare response record;
begin
  for response in
    with responses as (
      select q.assignment_id, q.item_position, q.pronunciation_recorded_at, q.verdict,
        q.pronunciation_status, 'initial' as source,
        q.assignment_id::text || ':' || q.question as event_key
      from public.assignment_check_questions q where q.pronunciation_recorded_at is not null
      union all
      select q.assignment_id, q.item_position, q.pronunciation_recorded_at, q.verdict,
        q.pronunciation_status, 'retake', q.assignment_id::text || ':' || q.round_number || ':' || q.question
      from public.assignment_followup_questions q
      where q.kind = 'retake' and q.pronunciation_recorded_at is not null
    )
    select a.student_id, i.word_version_id, r.* from responses r
    join public.assignments a on a.id = r.assignment_id
    join public.assignment_items i on i.assignment_id = r.assignment_id and i.position = r.item_position
    order by r.pronunciation_recorded_at, r.source, r.event_key
  loop
    perform private.apply_review_outcome(response.student_id, response.word_version_id, response.source,
      response.event_key, response.pronunciation_recorded_at, response.verdict, response.pronunciation_status, null);
  end loop;
end
$$;
create trigger queue_initial_word after update of pronunciation_status on public.assignment_check_questions
  for each row execute function private.record_assignment_review_outcome();
create trigger queue_retake_word after update of pronunciation_status on public.assignment_followup_questions
  for each row execute function private.record_assignment_review_outcome();
