create table public.oral_checks (
  id uuid primary key default gen_random_uuid(),
  group_id uuid not null references public.groups(id),
  student_id uuid not null references public.profiles(id),
  teacher_id uuid not null references public.profiles(id),
  started_at timestamptz not null default now(),
  finished_at timestamptz,
  finished_by uuid references public.profiles(id),
  check ((finished_at is null) = (finished_by is null))
);

create unique index oral_checks_one_draft on public.oral_checks(group_id, student_id) where finished_at is null;
create index oral_checks_history_lookup on public.oral_checks(group_id, student_id, started_at desc);

create table public.oral_check_items (
  oral_check_id uuid not null references public.oral_checks(id),
  position integer not null check (position between 1 and 12),
  word_version_id uuid not null references public.word_versions(id),
  selection text not null check (selection in ('weak', 'established', 'other')),
  result text check (result in ('correct', 'incorrect', 'skipped')),
  pronunciation text check (pronunciation in ('clear', 'issue', 'not_checked')),
  spelling text check (spelling in ('correct', 'incorrect', 'not_checked')),
  note text check (length(note) <= 300),
  primary key (oral_check_id, position),
  unique (oral_check_id, word_version_id)
);

alter table public.oral_checks enable row level security;
alter table public.oral_check_items enable row level security;
revoke all on public.oral_checks, public.oral_check_items from public, anon, authenticated;
create trigger audit_change after insert or update or delete on public.oral_checks
  for each row execute function private.audit_change();

create function private.can_check_student(target_group uuid, target_student uuid) returns boolean
language sql stable set search_path = ''
as $$
  select private.teaches(target_group) and exists (
    select 1 from public.enrollments e
    join public.profiles p on p.id = e.student_id and p.active
    join public.user_roles r on r.user_id = e.student_id and r.role = 'student'
    where e.group_id = target_group and e.student_id = target_student and e.withdrawn_at is null
  )
$$;
revoke all on function private.can_check_student(uuid, uuid) from public, anon, authenticated;

create function public.read_oral_checks(target_group uuid, target_student uuid) returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
begin
  if not private.can_check_student(target_group, target_student) then raise insufficient_privilege; end if;
  return jsonb_build_object(
    'group_id', target_group,
    'group_name', (select g.name from public.groups g where g.id = target_group),
    'student_id', target_student,
    'student_name', (select p.display_name from public.profiles p where p.id = target_student),
    'checks', coalesce((
      select jsonb_agg(jsonb_build_object('id', c.id, 'started_at', c.started_at, 'finished_at', c.finished_at,
        'total', stats.total, 'correct', case when c.finished_at is not null then stats.correct end)
        order by c.started_at desc, c.id)
      from public.oral_checks c
      cross join lateral (
        select count(*) as total, count(*) filter (where i.result = 'correct') as correct
        from public.oral_check_items i where i.oral_check_id = c.id
      ) stats
      where c.group_id = target_group and c.student_id = target_student
    ), '[]'::jsonb)
  );
end
$$;

create function public.start_oral_check(target_group uuid, target_student uuid) returns uuid
language plpgsql security definer set search_path = ''
as $$
declare
  target uuid;
  selected_versions uuid[];
  selected_categories text[];
begin
  if not private.can_check_student(target_group, target_student) then raise insufficient_privilege; end if;
  perform 1 from public.enrollments e
  where e.group_id = target_group and e.student_id = target_student and e.withdrawn_at is null
  for update;
  if not found or not private.can_check_student(target_group, target_student) then
    raise insufficient_privilege;
  end if;

  select c.id into target from public.oral_checks c
    where c.group_id = target_group and c.student_id = target_student and c.finished_at is null;
  if found then return target; end if;

  with assigned_items as materialized (
    select a.id as assignment_id, a.assigned_on, i.position, v.sense_id, v.id as version_id, v.content
    from public.assignments a
    join public.assignment_items i on i.assignment_id = a.id
    join public.word_versions v on v.id = i.word_version_id
    where a.group_id = target_group and a.student_id = target_student
      and a.assigned_on <= (now() at time zone 'Asia/Tashkent')::date
  ), latest_assigned as (
    select distinct on (i.sense_id) i.sense_id, i.version_id, i.content
    from assigned_items i
    order by i.sense_id, i.assigned_on desc, i.assignment_id, i.position
  ), written_answers as (
    select i.sense_id, q.answered_at, q.verdict
    from assigned_items i
    join public.assignment_check_questions q on q.assignment_id = i.assignment_id and q.item_position = i.position
    where q.answered_at is not null
    union all
    select i.sense_id, q.answered_at, q.verdict
    from assigned_items i
    join public.assignment_followup_questions q on q.assignment_id = i.assignment_id and q.item_position = i.position
    where q.kind = 'retake' and q.answered_at is not null
  ), latest_verdict as (
    select distinct on (a.sense_id) a.sense_id, a.verdict
    from written_answers a
    order by a.sense_id, a.answered_at desc, a.verdict
  ), categorized as materialized (
    select a.version_id, lower(btrim(a.content->>'translation')) as prompt_key, case
      when s.weak or v.verdict in ('incorrect', 'spelling') then 'weak'
      when s.independent_successes > 0 or s.mastered_at is not null or v.verdict = 'correct' then 'established'
      else 'other'
    end as category, random() as random_weight
    from latest_assigned a
    left join latest_verdict v on v.sense_id = a.sense_id
    left join public.learner_word_state s on s.student_id = target_student and s.sense_id = a.sense_id
  ), unique_prompts as (
    select distinct on (c.prompt_key) c.version_id, c.category, c.random_weight
    from categorized c
    order by c.prompt_key, case c.category when 'weak' then 0 when 'established' then 1 else 2 end, c.random_weight
  ), ranked as (
    select p.*, row_number() over (partition by p.category order by p.random_weight) as category_rank
    from unique_prompts p
  ), selected as (
    select r.version_id, r.category, r.random_weight
    from ranked r
    order by case
      when r.category in ('weak', 'established') and r.category_rank <= 6 then 0
      when r.category in ('weak', 'established') then 1
      else 2
    end, r.random_weight
    limit 12
  )
  select array_agg(version_id order by random_weight), array_agg(category order by random_weight)
    into selected_versions, selected_categories from selected;
  if selected_versions is null then return null; end if;

  insert into public.oral_checks(group_id, student_id, teacher_id)
    values (target_group, target_student, auth.uid()) returning id into target;
  insert into public.oral_check_items(oral_check_id, position, word_version_id, selection)
    select target, i.ordinality, i.version_id, i.category
    from unnest(selected_versions, selected_categories) with ordinality as i(version_id, category, ordinality);
  return target;
end
$$;

create function public.read_oral_check(target uuid) returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
declare oral public.oral_checks%rowtype;
begin
  select * into oral from public.oral_checks c where c.id = target;
  if not found or not private.can_check_student(oral.group_id, oral.student_id) then
    raise insufficient_privilege;
  end if;
  return jsonb_build_object(
    'id', oral.id, 'group_id', oral.group_id, 'student_id', oral.student_id,
    'started_at', oral.started_at, 'finished_at', oral.finished_at,
    'items', coalesce((
      select jsonb_agg(jsonb_build_object(
        'position', i.position, 'word_version_id', i.word_version_id, 'prompt', v.content->>'translation',
        'expected', v.content->>'word', 'selection', i.selection, 'result', i.result,
        'pronunciation', i.pronunciation, 'spelling', i.spelling, 'note', i.note
      ) order by i.position)
      from public.oral_check_items i join public.word_versions v on v.id = i.word_version_id
      where i.oral_check_id = target
    ), '[]'::jsonb)
  );
end
$$;

create function public.finish_oral_check(target uuid, results jsonb) returns void
language plpgsql security definer set search_path = ''
as $$
declare
  oral public.oral_checks%rowtype;
  total integer;
  received integer;
begin
  select * into oral from public.oral_checks c where c.id = target;
  if not found or not private.can_check_student(oral.group_id, oral.student_id) then
    raise insufficient_privilege;
  end if;
  select * into oral from public.oral_checks c where c.id = target for update;
  if not found or not private.can_check_student(oral.group_id, oral.student_id) then
    raise insufficient_privilege;
  end if;
  if oral.finished_at is not null then return; end if;

  if jsonb_typeof(results) is distinct from 'array' or octet_length(results::text) > 32000 then
    raise invalid_parameter_value;
  end if;
  select count(*) into total from public.oral_check_items i where i.oral_check_id = target;
  if jsonb_array_length(results) <> total or total = 0 or exists (
    select 1 from jsonb_array_elements(results) as r(item)
    where jsonb_typeof(r.item) is distinct from 'object'
      or jsonb_typeof(r.item->'position') is distinct from 'number'
      or coalesce(r.item->>'position', '') !~ '^([1-9]|1[0-2])$'
      or coalesce(r.item->>'result', '') not in ('correct', 'incorrect', 'skipped')
      or coalesce(r.item->>'pronunciation', 'not_checked') not in ('clear', 'issue', 'not_checked')
      or coalesce(r.item->>'spelling', 'not_checked') not in ('correct', 'incorrect', 'not_checked')
      or coalesce(jsonb_typeof(r.item->'note'), 'null') not in ('null', 'string')
      or length(r.item->>'note') > 300
  ) then raise invalid_parameter_value; end if;

  select count(distinct i.position) into received
  from jsonb_to_recordset(results) as r(position integer)
  join public.oral_check_items i on i.oral_check_id = target and i.position = r.position;
  if received <> total then raise invalid_parameter_value; end if;

  update public.oral_check_items i set result = r.result,
    pronunciation = coalesce(r.pronunciation, 'not_checked'), spelling = coalesce(r.spelling, 'not_checked'),
    note = nullif(btrim(r.note), '')
  from jsonb_to_recordset(results) as r(position integer, result text, pronunciation text, spelling text, note text)
  where i.oral_check_id = target and i.position = r.position;
  update public.oral_checks c set finished_at = now(), finished_by = auth.uid() where c.id = target;
end
$$;

revoke all on function public.read_oral_checks(uuid, uuid), public.start_oral_check(uuid, uuid),
  public.read_oral_check(uuid), public.finish_oral_check(uuid, jsonb) from public, anon, authenticated;
grant execute on function public.read_oral_checks(uuid, uuid), public.start_oral_check(uuid, uuid),
  public.read_oral_check(uuid), public.finish_oral_check(uuid, jsonb) to authenticated;
