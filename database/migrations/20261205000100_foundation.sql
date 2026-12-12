create schema private;
revoke all on schema private from public;
grant usage on schema private to authenticated;

create type public.app_role as enum ('student', 'teacher', 'manager', 'admin');

create table public.profiles (
  id uuid primary key references auth.users(id),
  display_name text not null check (length(trim(display_name)) > 0),
  active boolean not null default true
);

create table public.user_roles (
  user_id uuid references public.profiles(id),
  role public.app_role,
  primary key (user_id, role)
);

create table public.groups (
  id uuid primary key default gen_random_uuid(),
  name text not null,
  level text not null,
  starts_on date not null
);

create table public.enrollments (
  group_id uuid references public.groups(id),
  student_id uuid references public.profiles(id),
  primary key (group_id, student_id)
);
create index on public.enrollments (student_id, group_id);

create table public.teacher_groups (
  teacher_id uuid references public.profiles(id),
  group_id uuid references public.groups(id),
  primary key (teacher_id, group_id)
);

create table public.manager_students (
  manager_id uuid references public.profiles(id),
  student_id uuid references public.profiles(id),
  primary key (manager_id, student_id)
);

create table public.audit_logs (
  id bigint generated always as identity primary key,
  occurred_at timestamptz not null default now(),
  actor_id uuid,
  source_role text not null,
  relation_name text not null,
  operation text not null,
  subject jsonb not null
);

-- A JWT must still refer to an existing Auth session. This also invalidates
-- access tokens before expiry after sign-out or administrative revocation.
create function private.session_is_live() returns boolean
language sql stable security definer set search_path = ''
as $$
  select exists (
    select 1 from auth.sessions s
    join public.profiles p on p.id = s.user_id
    where s.id::text = auth.jwt()->>'session_id'
      and p.id = auth.uid() and p.active
      and (s.not_after is null or s.not_after > now())
  )
$$;

create function private.has_role(required public.app_role) returns boolean
language sql stable security definer set search_path = ''
as $$
  select private.session_is_live() and exists (
    select 1 from public.user_roles where user_id = auth.uid() and role = required
  )
$$;

create function private.teaches(target uuid) returns boolean
language sql stable security definer set search_path = ''
as $$
  select private.has_role('teacher') and exists (
    select 1 from public.teacher_groups where teacher_id = auth.uid() and group_id = target
  )
$$;

create function private.sees_profile(target uuid) returns boolean
language sql stable security definer set search_path = ''
as $$
  select (private.session_is_live() and target = auth.uid())
    or private.has_role('admin')
    or (private.has_role('teacher') and exists (
      select 1 from public.teacher_groups t
      join public.enrollments e using (group_id)
      where t.teacher_id = auth.uid() and e.student_id = target
    ))
    or (private.has_role('manager') and exists (
      select 1 from public.manager_students
      where manager_id = auth.uid() and student_id = target
    ))
$$;

create function private.enrolled(target uuid) returns boolean
language sql stable security definer set search_path = ''
as $$
  select private.has_role('student') and exists (
    select 1 from public.enrollments where student_id = auth.uid() and group_id = target
  )
$$;

create function private.audit_change() returns trigger
language plpgsql security definer set search_path = ''
as $$
declare
  row_data jsonb;
begin
  if tg_op = 'DELETE' then row_data := to_jsonb(old);
  else row_data := to_jsonb(new);
  end if;
  insert into public.audit_logs(actor_id, source_role, relation_name, operation, subject)
  values (auth.uid(), coalesce(auth.jwt()->>'role', session_user), tg_table_name, tg_op,
    row_data - 'display_name' - 'name');
  return null;
end
$$;

create function private.revoke_on_deactivation() returns trigger
language plpgsql security definer set search_path = ''
as $$
begin
  if old.active and not new.active then
    delete from auth.sessions where user_id = new.id;
  end if;
  return new;
end
$$;

create trigger revoke_on_deactivation after update of active on public.profiles
  for each row execute function private.revoke_on_deactivation();

do $$
declare
  relation text;
begin
  foreach relation in array array['profiles', 'user_roles', 'groups', 'enrollments', 'teacher_groups', 'manager_students', 'audit_logs']
  loop
    execute format('alter table public.%I enable row level security', relation);
    execute format('revoke all on public.%I from anon, authenticated', relation);
    execute format('grant select on public.%I to authenticated', relation);
    if relation <> 'audit_logs' then
      execute format('create trigger audit_change after insert or update or delete on public.%I for each row execute function private.audit_change()', relation);
    end if;
  end loop;
end
$$;

revoke all on all functions in schema private from public;
grant execute on function private.session_is_live(), private.has_role(public.app_role),
  private.teaches(uuid), private.sees_profile(uuid), private.enrolled(uuid) to authenticated;

create policy profile_read on public.profiles for select to authenticated
  using (private.sees_profile(id));
create policy role_read on public.user_roles for select to authenticated
  using ((user_id = auth.uid() and private.session_is_live()) or private.has_role('admin'));
create policy group_read on public.groups for select to authenticated
  using (private.has_role('admin') or private.teaches(id) or private.enrolled(id));
create policy enrollment_read on public.enrollments for select to authenticated
  using (private.has_role('admin') or private.teaches(group_id)
    or (student_id = auth.uid() and private.has_role('student')));
create policy teacher_group_read on public.teacher_groups for select to authenticated
  using (private.has_role('admin') or (teacher_id = auth.uid() and private.has_role('teacher')));
create policy manager_student_read on public.manager_students for select to authenticated
  using (private.has_role('admin') or (manager_id = auth.uid() and private.has_role('manager')));
create policy audit_read on public.audit_logs for select to authenticated using (private.has_role('admin'));
