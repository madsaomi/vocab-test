alter table public.groups
  add column words_per_day smallint not null default 10 check (words_per_day between 1 and 100),
  add column teaching_days smallint[] not null default array[1,2,3,4,5]::smallint[]
    check (cardinality(teaching_days) between 1 and 5
      and teaching_days <@ array[1,2,3,4,5]::smallint[]);

create table public.group_pauses (
  id uuid primary key default gen_random_uuid(),
  group_id uuid not null references public.groups(id),
  first_day date not null,
  last_day date not null,
  reason text not null check (length(trim(reason)) between 1 and 120),
  check (first_day <= last_day)
);
create index on public.group_pauses (group_id, first_day);
alter table public.group_pauses enable row level security;
revoke all on public.group_pauses from anon, authenticated;
grant select on public.group_pauses to authenticated;
create policy group_pauses_read on public.group_pauses for select to authenticated
  using (private.has_role('admin'));
create trigger audit_change after insert or update or delete on public.group_pauses
  for each row execute function private.audit_change();
create function public.configure_group_calendar(target uuid, word_count smallint, weekdays smallint[])
returns void
language plpgsql security definer set search_path = ''
as $$
begin
  if not private.has_role('admin') then
    raise insufficient_privilege using message = 'Administrator required';
  end if;
  if word_count is null or word_count not between 1 and 100 or weekdays is null
    or cardinality(weekdays) not between 1 and 5
    or not (weekdays <@ array[1,2,3,4,5]::smallint[]) then
    raise invalid_parameter_value using message = 'Invalid calendar settings';
  end if;
  update public.groups
  set words_per_day = word_count, teaching_days = array(select distinct day from unnest(weekdays) days(day) order by day)
  where id = target;
  if not found then raise no_data_found; end if;
end
$$;

create function public.schedule_group_pause(target uuid, first_day date, last_day date, reason text)
returns uuid
language plpgsql security definer set search_path = ''
as $$
declare pause_id uuid;
begin
  if not private.has_role('admin') then
    raise insufficient_privilege using message = 'Administrator required';
  end if;
  if first_day is null or last_day is null or first_day > last_day
    or first_day <= (now() at time zone 'Asia/Tashkent')::date
    or length(coalesce(btrim(reason), '')) not between 1 and 120 then
    raise invalid_parameter_value using message = 'Invalid future pause';
  end if;
  insert into public.group_pauses(group_id, first_day, last_day, reason)
  values (target, first_day, last_day, btrim(reason)) returning id into pause_id;
  return pause_id;
end
$$;

create function public.cancel_group_pause(target uuid, pause_id uuid)
returns void
language plpgsql security definer set search_path = ''
as $$
begin
  if not private.has_role('admin') then
    raise insufficient_privilege using message = 'Administrator required';
  end if;
  delete from public.group_pauses where id = pause_id and group_id = target
    and first_day > (now() at time zone 'Asia/Tashkent')::date;
  if not found then raise no_data_found; end if;
end
$$;

-- Return instructional ordinals from the group's start, independent of the displayed window.
create function public.preview_group_calendar(target uuid, from_day date, day_count integer)
returns table (calendar_date date, study_day integer, new_words smallint, status text, deadline_at timestamptz)
language plpgsql stable security definer set search_path = ''
as $$
declare group_record public.groups%rowtype;
begin
  if not private.has_role('admin') then
    raise insufficient_privilege using message = 'Administrator required';
  end if;
  if from_day is null or from_day not between date '0001-01-01' and date '9999-12-01'
    or day_count is null or day_count not between 1 and 31 then
    raise invalid_parameter_value using message = 'Invalid preview window';
  end if;
  select * into group_record from public.groups where id = target;
  if not found then raise no_data_found; end if;

  return query
  with days as (
    select date_range.day::date as day
    from generate_series(least(group_record.starts_on, from_day)::timestamp,
      (from_day + day_count - 1)::timestamp, interval '1 day') date_range(day)
  ), classified as (
    select day, case
      when day < group_record.starts_on then 'before_start'
      when extract(isodow from day)::smallint <> all(group_record.teaching_days) then 'review_only'
      when exists (select 1 from public.group_pauses p
        where p.group_id = target and day between p.first_day and p.last_day) then 'pause'
      else 'new_words'
    end as kind
    from days
  ), numbered as (
    select day, kind, count(*) filter (where kind = 'new_words') over (order by day) as ordinal
    from classified
  )
  select day, case when kind = 'new_words' then ordinal::integer end,
    case when kind = 'new_words' then group_record.words_per_day else 0::smallint end, kind,
    case when kind = 'new_words' then (day + 1)::timestamp at time zone 'Asia/Tashkent' end
  from numbered where day >= from_day order by day;
end
$$;

revoke all on function public.configure_group_calendar(uuid, smallint, smallint[]),
  public.schedule_group_pause(uuid, date, date, text), public.cancel_group_pause(uuid, uuid),
  public.preview_group_calendar(uuid, date, integer) from public, anon;
grant execute on function public.configure_group_calendar(uuid, smallint, smallint[]),
  public.schedule_group_pause(uuid, date, date, text), public.cancel_group_pause(uuid, uuid),
  public.preview_group_calendar(uuid, date, integer) to authenticated;
