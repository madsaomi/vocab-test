create function private.group_calendar(target uuid, from_day date, day_count integer)
returns table (calendar_date date, study_day integer, new_words smallint, status text, deadline_at timestamptz)
language plpgsql stable security definer set search_path = ''
as $$
declare group_record public.groups%rowtype;
begin
  if from_day is null or from_day not between date '0001-01-01' and date '9999-12-01'
    or day_count is null or day_count < 1 then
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

revoke all on function private.group_calendar(uuid,date,integer) from public, anon, authenticated;
create or replace function public.preview_group_calendar(target uuid, from_day date, day_count integer)
returns table (calendar_date date, study_day integer, new_words smallint, status text, deadline_at timestamptz)
language plpgsql stable security definer set search_path = ''
as $$
begin
  if not private.has_role('admin') then raise insufficient_privilege; end if;
  if day_count not between 1 and 31 then raise invalid_parameter_value; end if;
  return query select * from private.group_calendar(target, from_day, day_count);
end
$$;

alter table public.enrollments add column enrolled_on date;
update public.enrollments e set enrolled_on = g.starts_on from public.groups g where e.group_id = g.id;
alter table public.enrollments alter column enrolled_on set not null,
  alter column enrolled_on set default ((now() at time zone 'Asia/Tashkent')::date);
create function private.reset_enrollment_date() returns trigger language plpgsql set search_path = '' as $$
begin
  if old.withdrawn_at is not null and new.withdrawn_at is null then
    new.enrolled_on := (now() at time zone 'Asia/Tashkent')::date;
  end if;
  return new;
end
$$;
create trigger enrollment_date before update of withdrawn_at on public.enrollments
for each row execute function private.reset_enrollment_date();

create table public.assignments (
  id uuid primary key default gen_random_uuid(),
  student_id uuid not null references public.profiles(id),
  group_id uuid not null references public.groups(id),
  assigned_on date not null,
  study_day integer not null,
  deadline_at timestamptz not null,
  completed_at timestamptz,
  unique(student_id,group_id,assigned_on),
  unique(student_id,group_id,study_day)
);
create table public.assignment_items (
  assignment_id uuid references public.assignments(id),
  position integer not null,
  word_version_id uuid not null references public.word_versions(id),
  primary key(assignment_id,position)
);
alter table public.assignments enable row level security;
alter table public.assignment_items enable row level security;
revoke all on public.assignments, public.assignment_items from public, anon, authenticated;

create function private.issue_assignments(learner uuid, through_day date) returns void
language plpgsql security definer set search_path = ''
as $$
declare g record;
begin
  for g in select gr.id,gr.level,gr.starts_on,min(e.enrolled_on) as first_enrollment
    from public.groups gr join public.enrollments e on e.group_id = gr.id and e.withdrawn_at is null
    where (learner is null or e.student_id = learner) and gr.starts_on <= through_day and e.enrolled_on <= through_day
    group by gr.id order by gr.id
  loop
    with calendar as materialized (
      select * from private.group_calendar(g.id, greatest(g.starts_on,g.first_enrollment),
        through_day - greatest(g.starts_on,g.first_enrollment) + 1) where study_day is not null
    ), plans as materialized (
      select c.*, words.ids from calendar c cross join lateral (
        select array_agg(v.id order by v.content->>'word_key',v.content->>'sense_key') as ids
        from (
          select distinct on (sense_id) id,content from public.word_versions
          where created_at < c.deadline_at order by sense_id,version desc
        ) v where v.content->>'level' = g.level and (v.content->>'day')::integer = c.study_day
      ) words where cardinality(words.ids) between 1 and c.new_words
    ), issued as (
      insert into public.assignments(student_id,group_id,assigned_on,study_day,deadline_at)
      select e.student_id,g.id,p.calendar_date,p.study_day,p.deadline_at from plans p
      join public.enrollments e on e.group_id = g.id and e.withdrawn_at is null and e.enrolled_on <= p.calendar_date
      join public.profiles s on s.id = e.student_id and s.active
      join public.user_roles r on r.user_id = s.id and r.role = 'student'
      where learner is null or learner = e.student_id
      order by e.student_id,p.calendar_date
      on conflict do nothing returning id,assigned_on
    )
    insert into public.assignment_items(assignment_id,position,word_version_id)
    select i.id,u.position,u.version_id from issued i join plans p on p.calendar_date=i.assigned_on
    cross join lateral unnest(p.ids) with ordinality u(version_id,position);
  end loop;
end
$$;
revoke all on function private.issue_assignments(uuid,date) from public, anon, authenticated;

create function public.my_daily_work() returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare today date := (now() at time zone 'Asia/Tashkent')::date;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;
  perform private.issue_assignments(auth.uid(),today);
  return jsonb_build_object('today', today,'assignments', coalesce((
    select jsonb_agg(jsonb_build_object('id',a.id,'date',a.assigned_on,'day',a.study_day,
      'deadline',a.deadline_at,'group',g.name,'words',(
        select jsonb_agg(jsonb_build_object('word',v.content->>'word','translation',v.content->>'translation')
          order by i.position) from public.assignment_items i join public.word_versions v on v.id=i.word_version_id
        where i.assignment_id=a.id
      )) order by a.assigned_on desc,g.name)
    from public.assignments a join public.groups g on g.id=a.group_id
    where a.student_id=auth.uid() and a.completed_at is null and a.assigned_on<=today
  ),'[]'::jsonb));
end
$$;
revoke all on function public.my_daily_work() from public, anon;
grant execute on function public.my_daily_work() to authenticated;
create extension if not exists pg_cron;
select cron.schedule('issue-vocabulary-assignments','5 * * * *',
  $$select private.issue_assignments(null,(now() at time zone 'Asia/Tashkent')::date)$$);


