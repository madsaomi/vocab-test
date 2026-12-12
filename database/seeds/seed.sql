-- Synthetic local fixtures. The password is intentionally public.
with fixtures(id, email, display_name, role) as (values
  ('00000000-0000-4000-8000-000000000001'::uuid, 'student-a@example.test', 'Ученик А', 'student'::public.app_role),
  ('00000000-0000-4000-8000-000000000002', 'student-b@example.test', 'Ученик Б', 'student'),
  ('00000000-0000-4000-8000-000000000003', 'teacher@example.test', 'Преподаватель', 'teacher'),
  ('00000000-0000-4000-8000-000000000004', 'manager@example.test', 'Менеджер', 'manager'),
  ('00000000-0000-4000-8000-000000000005', 'admin@example.test', 'Администратор', 'admin')
), users as (
  insert into auth.users (
    instance_id, id, aud, role, email, encrypted_password, email_confirmed_at,
    created_at, updated_at, raw_app_meta_data, raw_user_meta_data,
    confirmation_token, email_change, email_change_token_new, recovery_token
  )
  select '00000000-0000-0000-0000-000000000000', id, 'authenticated', 'authenticated',
    email, extensions.crypt('LocalVocabulary123!', extensions.gen_salt('bf')), now(),
    now(), now(), '{"provider":"email","providers":["email"]}', '{}', '', '', '', ''
  from fixtures returning id
), profiles as (
  insert into public.profiles (id, display_name)
  select fixtures.id, fixtures.display_name from fixtures join users using (id) returning id
)
insert into public.user_roles (user_id, role)
select fixtures.id, fixtures.role from fixtures join profiles using (id);

insert into auth.identities (provider_id, user_id, identity_data, provider, last_sign_in_at, created_at, updated_at)
select id::text, id, jsonb_build_object('sub', id::text, 'email', email, 'email_verified', true),
  'email', now(), now(), now()
from auth.users where email in (
  'student-a@example.test', 'student-b@example.test', 'teacher@example.test',
  'manager@example.test', 'admin@example.test'
);

insert into public.groups (id, name, level, starts_on) values
  ('10000000-0000-4000-8000-000000000001', 'Beginner А', 'Beginner', '2026-12-07'),
  ('10000000-0000-4000-8000-000000000002', 'Beginner Б', 'Beginner', '2026-12-14');

insert into public.enrollments values
  ('10000000-0000-4000-8000-000000000001', '00000000-0000-4000-8000-000000000001'),
  ('10000000-0000-4000-8000-000000000002', '00000000-0000-4000-8000-000000000002');

insert into public.teacher_groups values
  ('00000000-0000-4000-8000-000000000003', '10000000-0000-4000-8000-000000000001');

insert into public.manager_students values
  ('00000000-0000-4000-8000-000000000004', '00000000-0000-4000-8000-000000000001');

-- DEV-ONLY pronunciation signing secret (see 20261207000500_signed_pronunciation.sql). It is public and
-- must never be used outside local development; .env.local carries the same PRONUNCIATION_SIGNING_SECRET.
insert into private.app_secrets (name, value)
values ('pronunciation_signing_secret', 'dev-only-pronunciation-signing-secret-NOT-FOR-PRODUCTION')
on conflict (name) do nothing;
