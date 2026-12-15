-- Least-privilege grants for the web role vocab_app. Run as the database owner by
-- `manage.py provision_db_roles` after migrate; safe to re-run (starts from a clean slate).
--
-- vocab_app is NOINHERIT: membership in anon/authenticated/service_role only allows
-- `set local role ...` (legacy.rpc / service_rpc_sync), it does not lend their privileges
-- to the connection itself. Everything below is what the Django code does as vocab_app
-- directly, outside those role switches.

revoke all on all tables in schema public, auth, private from vocab_app;
revoke all on all sequences in schema public, auth, private from vocab_app;
revoke all on all functions in schema public, auth, private from vocab_app;
revoke all on schema auth, private from vocab_app;

-- Sessions (django.contrib.sessions.backends.db): read, create, refresh, expire.
grant select, insert, update, delete on public.django_session to vocab_app;

-- Accounts (AUTH_USER_MODEL): login lookup, last_login and password change. Accounts are created only
-- by owner commands (load_seed, create_admin). Group/permission link tables are not touched by the app.
-- UPDATE is column-level: login saves update_fields=["last_login"], password change and hash upgrades
-- save update_fields=["password"]; username, is_staff, is_active, ... stay owner-only.
grant select on public.student_port_account to vocab_app;
grant update (password, last_login) on public.student_port_account to vocab_app;

-- auth.sessions: created at login, checked on every request by RevokedSessionMiddleware,
-- deleted at logout and by "sign out everywhere" / password change.
grant usage on schema auth to vocab_app;
grant select, insert, delete on auth.sessions to vocab_app;

-- AccountBackend.user_can_authenticate, RevokedSessionMiddleware, Account.roles() read these
-- two RLS-protected tables as the connection role. Existing policies target `authenticated`
-- only, so add read-only policies for vocab_app and restrict columns to what is read.
grant select (id, active) on public.profiles to vocab_app;
grant select (user_id, role) on public.user_roles to vocab_app;
drop policy if exists vocab_app_read on public.profiles;
create policy vocab_app_read on public.profiles for select to vocab_app using (true);
drop policy if exists vocab_app_read on public.user_roles;
create policy vocab_app_read on public.user_roles for select to vocab_app using (true);

-- Login rate limiting (login_view.py) calls these SECURITY DEFINER functions.
grant usage on schema private to vocab_app;
grant execute on function private.login_blocked(text, integer, interval) to vocab_app;
grant execute on function private.register_login_failure(text) to vocab_app;
grant execute on function private.manage_student(uuid,uuid,uuid,text,text,text,text) to vocab_app;
grant execute on function private.manage_staff(uuid,uuid,uuid,text,text,text,text,text) to vocab_app;
