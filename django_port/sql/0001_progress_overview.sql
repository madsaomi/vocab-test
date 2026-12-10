-- Progress overview for the student cabinet (SPEC §4, §7; DESIGN.md «Кабинет»).
-- One function, public.my_progress_overview(), returns the interval ladder, the
-- mastered word count, a 7-day review forecast, a 12-week practice calendar and
-- the current streak. Everything is counted from real data only (learner_word_state
-- and review_history); no invented numbers.

create function public.my_progress_overview() returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
declare
  learner uuid := auth.uid();
  today date := (now() at time zone 'Asia/Tashkent')::date;
  short_mins integer;
  day_two integer;
  day_week integer;
  day_month integer;
  day_extended integer;
  stages jsonb;
  mastered integer;
  forecast jsonb;
  activity jsonb;
  streak integer;
begin
  if not private.has_role('student') then
    raise insufficient_privilege;
  end if;

  -- Step durations come from review_settings; SPEC §7 values are the fallback when
  -- the singleton row is missing.
  select s.short_minutes, s.day_two, s.day_week, s.day_month, s.day_extended
    into short_mins, day_two, day_week, day_month, day_extended
    from public.review_settings s where s.id;
  if not found then
    short_mins := 120; day_two := 2; day_week := 7; day_month := 30; day_extended := 60;
  end if;

  -- Interval ladder: words at each stage. Mastered words are counted separately.
  select jsonb_agg(jsonb_build_object(
        'stage', steps.stage,
        'label', steps.label,
        'count', coalesce(counts.n, 0)
      ) order by steps.stage)
    into stages
  from (
    values
      (0::integer, case when short_mins % 60 = 0
          then (short_mins / 60)::text || ' ч'
          else short_mins::text || ' мин' end),
      (1::integer, day_two::text || ' д'),
      (2::integer, day_week::text || ' д'),
      (3::integer, day_month::text || ' д'),
      (4::integer, day_extended::text || ' д')
  ) as steps(stage, label)
  left join (
    select w.stage, count(*)::integer as n
    from public.learner_word_state w
    where w.student_id = learner and w.mastered_at is null
    group by w.stage
  ) counts on counts.stage = steps.stage;

  select count(*)::integer into mastered
    from public.learner_word_state w
    where w.student_id = learner and w.mastered_at is not null;

  -- 7-day forecast by Asia/Tashkent from next_due_at. Today also includes overdue
  -- words, whose next_due_at lies in the past.
  select jsonb_agg(jsonb_build_object('day', d.day::text, 'count', coalesce(f.n, 0))
        order by d.day)
    into forecast
  from generate_series(0, 6) as g(i)
  cross join lateral (select (today + g.i)::date as day) d
  left join lateral (
    select count(*)::integer as n
    from public.learner_word_state w
    where w.student_id = learner
      and w.next_due_at is not null
      and (
        (g.i = 0 and (w.next_due_at at time zone 'Asia/Tashkent')::date <= d.day)
        or (g.i > 0 and (w.next_due_at at time zone 'Asia/Tashkent')::date = d.day)
      )
  ) f on true;

  -- 12-week practice calendar from review_history (one row per answered word).
  select jsonb_agg(jsonb_build_object('day', d.day::text, 'count', coalesce(a.n, 0))
        order by d.day)
    into activity
  from generate_series(0, 83) as g(i)
  cross join lateral (select (today - 83 + g.i)::date as day) d
  left join lateral (
    select count(*)::integer as n
    from public.review_history h
    where h.student_id = learner
      and (h.checked_at at time zone 'Asia/Tashkent')::date = d.day
  ) a on true;

  -- Current streak: length of the run of active days that ends today.
  with active as (
    select distinct (h.checked_at at time zone 'Asia/Tashkent')::date as day
    from public.review_history h
    where h.student_id = learner
  ),
  islands as (
    select day, day - (row_number() over (order by day))::integer as grp
    from active
  )
  select count(*)::integer into streak
  from islands
  where grp = (select grp from islands where day = today);

  return jsonb_build_object(
    'stages', stages,
    'mastered', mastered,
    'forecast', forecast,
    'activity', activity,
    'streak', streak
  );
end
$$;

revoke all on function public.my_progress_overview() from public, anon, authenticated;
grant execute on function public.my_progress_overview() to authenticated;
