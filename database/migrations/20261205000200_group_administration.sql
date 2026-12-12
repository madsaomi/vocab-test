alter table public.groups add column manager_id uuid references public.profiles(id);
create index on public.groups (manager_id);

alter table public.enrollments add column withdrawn_at timestamptz;

create or replace function private.enrolled(target uuid) returns boolean
language sql stable security definer set search_path = ''
as $$
  select private.has_role('student') and exists (
    select 1 from public.enrollments
    where student_id = auth.uid() and group_id = target and withdrawn_at is null
  )
$$;

create or replace function private.sees_profile(target uuid) returns boolean
language sql stable security definer set search_path = ''
as $$
  select (private.session_is_live() and target = auth.uid())
    or private.has_role('admin')
    or (private.has_role('teacher') and exists (
      select 1 from public.teacher_groups t
      join public.enrollments e using (group_id)
      where t.teacher_id = auth.uid() and e.student_id = target and e.withdrawn_at is null
    ))
    or (private.has_role('manager') and (
      exists (
        select 1 from public.manager_students where manager_id = auth.uid() and student_id = target
      ) or exists (
        select 1 from public.groups g join public.enrollments e on e.group_id = g.id
        where g.manager_id = auth.uid() and e.student_id = target and e.withdrawn_at is null
      )
    ))
$$;

create function public.save_group(
  target uuid, creating boolean, group_name text, group_level text, start_date date,
  teacher uuid, manager uuid, students uuid[]
) returns void
language plpgsql security definer set search_path = ''
as $$
begin
  if not private.has_role('admin') then
    raise insufficient_privilege using message = 'Administrator required';
  end if;

  if target is null or creating is null or start_date is null
    or length(coalesce(btrim(group_name), '')) not between 1 and 120
    or length(coalesce(btrim(group_level), '')) not between 1 and 60
    or students is null then
    raise invalid_parameter_value using message = 'Invalid group fields';
  end if;

  if not exists (
    select 1 from public.profiles p join public.user_roles r on r.user_id = p.id
    where p.id = teacher and p.active and r.role = 'teacher'
  ) or not exists (
    select 1 from public.profiles p join public.user_roles r on r.user_id = p.id
    where p.id = manager and p.active and r.role = 'manager'
  ) or exists (
    select 1 from unnest(students) selected(id)
    where not exists (
      select 1 from public.profiles p join public.user_roles r on r.user_id = p.id
      where p.id = selected.id and p.active and r.role = 'student'
    )
  ) then
    raise invalid_parameter_value using message = 'An assigned account is inactive or lacks the required role';
  end if;

  if creating then
    insert into public.groups(id, name, level, starts_on, manager_id)
    values (target, btrim(group_name), btrim(group_level), start_date, manager);
  else
    update public.groups set name = btrim(group_name), level = btrim(group_level),
      starts_on = start_date, manager_id = manager
    where id = target;
    if not found then
      raise no_data_found using message = 'Group not found';
    end if;
  end if;

  delete from public.teacher_groups where group_id = target and teacher_id <> teacher;
  insert into public.teacher_groups (teacher_id, group_id) values (teacher, target)
    on conflict do nothing;

  update public.enrollments set withdrawn_at = now()
  where group_id = target and withdrawn_at is null and not (student_id = any(students));

  insert into public.enrollments (group_id, student_id)
  select target, selected.id from (select distinct id from unnest(students) as student(id)) selected
  on conflict (group_id, student_id) do update set withdrawn_at = null
    where public.enrollments.withdrawn_at is not null;
end
$$;

revoke all on function public.save_group(uuid, boolean, text, text, date, uuid, uuid, uuid[]) from public, anon;
grant execute on function public.save_group(uuid, boolean, text, text, date, uuid, uuid, uuid[]) to authenticated;
