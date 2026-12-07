-- SPEC §3/§11: changing an active group's calendar must not change issued work.
-- (Root cause: group_calendar renumbered from starts_on with current weekdays; issue_assignments
-- replayed it with `on conflict do nothing` -> back-dated work / ordinal collisions.)
create table public.group_calendar_anchors (
  group_id uuid primary key references public.groups(id),
  effective_on date not null,
  day_offset integer not null check (day_offset >= 0)
);
alter table public.group_calendar_anchors enable row level security;
revoke all on public.group_calendar_anchors from public, anon, authenticated;
create trigger audit_change after insert or update or delete on public.group_calendar_anchors
  for each row execute function private.audit_change();

create index if not exists assignments_group_date_idx on public.assignments (group_id, assigned_on);

create or replace function private.group_calendar(target uuid, from_day date, day_count integer)
returns table (calendar_date date, study_day integer, new_words smallint, status text, deadline_at timestamptz)
language plpgsql stable security definer set search_path = ''
as $$
declare
  group_record public.groups%rowtype;
  anchor_on date;
  anchor_day integer;
begin
  if from_day is null or from_day not between date '0001-01-01' and date '9999-12-01'
    or day_count is null or day_count < 1 then
    raise invalid_parameter_value using message = 'Invalid preview window';
  end if;
  select * into group_record from public.groups where id = target;
  if not found then raise no_data_found; end if;
  select anchor.effective_on, anchor.day_offset into anchor_on, anchor_day
  from public.group_calendar_anchors anchor where anchor.group_id = target;

  return query
  with days as (
    select date_range.day::date as day
    from generate_series(least(group_record.starts_on, from_day)::timestamp,
      (from_day + day_count - 1)::timestamp, interval '1 day') date_range(day)
  ), classified as (
    select days.day, case
      when days.day < group_record.starts_on then 'before_start'
      when extract(isodow from days.day)::smallint <> all(group_record.teaching_days) then 'review_only'
      when exists (select 1 from public.group_pauses p
        where p.group_id = target and days.day between p.first_day and p.last_day) then 'pause'
      else 'new_words'
    end as kind,
    coalesce(days.day < anchor_on, false) as frozen
    from days
  ), numbered as (
    select c.day, c.kind, c.frozen, coalesce(anchor_day, 0)
      + count(*) filter (where c.kind = 'new_words' and not c.frozen) over (order by c.day) as ordinal
    from classified c
  ), history as (
    select issued.assigned_on as issued_on, min(issued.study_day) as issued_day,
      min(issued.deadline_at) as issued_deadline,
      max((select count(*) from public.assignment_items item where item.assignment_id = issued.id))::smallint
        as issued_words
    from public.assignments issued
    where anchor_on is not null and issued.group_id = target and issued.assigned_on < anchor_on
      and issued.assigned_on between from_day and from_day + day_count - 1
    group by issued.assigned_on
  )
  select n.day,
    case when n.frozen then h.issued_day when n.kind = 'new_words' then n.ordinal::integer end,
    case when n.frozen then coalesce(h.issued_words, 0::smallint)
      when n.kind = 'new_words' then group_record.words_per_day else 0::smallint end,
    case when n.frozen and h.issued_day is not null then 'new_words'
      when n.frozen and n.kind = 'new_words' then 'review_only' else n.kind end,
    case when n.frozen then h.issued_deadline
      when n.kind = 'new_words' then (n.day + 1)::timestamp at time zone 'Asia/Tashkent' end
  from numbered n left join history h on h.issued_on = n.day
  where n.day >= from_day order by n.day;
end
$$;
revoke all on function private.group_calendar(uuid,date,integer) from public, anon, authenticated;

-- Before the calendar of a group with issued work changes: issue anything already due under the
-- old calendar, then freeze history and continue numbering from the last issued Day.
create function private.anchor_group_calendar() returns trigger
language plpgsql security definer set search_path = ''
as $$
declare
  today date := (now() at time zone 'Asia/Tashkent')::date;
  last_day integer;
  last_date date;
begin
  perform private.issue_assignments(null, today);
  select max(a.study_day), max(a.assigned_on) into last_day, last_date
  from public.assignments a where a.group_id = old.id;
  if last_day is not null then
    insert into public.group_calendar_anchors as anchor (group_id, effective_on, day_offset)
    values (old.id, greatest(last_date + 1, today), last_day)
    on conflict (group_id) do update
      set effective_on = greatest(anchor.effective_on, excluded.effective_on),
        day_offset = greatest(anchor.day_offset, excluded.day_offset);
  end if;
  return new;
end
$$;
revoke all on function private.anchor_group_calendar() from public, anon, authenticated;

create trigger anchor_calendar before update of starts_on, teaching_days on public.groups
  for each row when (old.starts_on is distinct from new.starts_on
    or old.teaching_days is distinct from new.teaching_days)
  execute function private.anchor_group_calendar();
