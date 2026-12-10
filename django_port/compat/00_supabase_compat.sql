-- Supabase compatibility layer for a plain postgres:17 database.
--
-- Applied first, before every legacy migration in ../supabase/migrations, so those
-- files run unchanged. Everything here is idempotent: the same file can be re-run
-- on an existing database without error.
--
-- Provides:
--   * roles anon / authenticated / service_role (nologin), granted to the current user
--   * schema auth: users, sessions and auth.uid() / auth.role() / auth.jwt()
--   * schema extensions: pgcrypto (hmac, crypt, gen_salt) and fuzzystrmatch
--   * schema cron: a no-op cron.schedule() stub when pg_cron is not installed

-- ---------------------------------------------------------------------------
-- Roles (Supabase's anon / authenticated / service_role)
-- ---------------------------------------------------------------------------
do $$
begin
    if not exists (select 1 from pg_roles where rolname = 'anon') then
        create role anon nologin;
    end if;
    if not exists (select 1 from pg_roles where rolname = 'authenticated') then
        create role authenticated nologin;
    end if;
    if not exists (select 1 from pg_roles where rolname = 'service_role') then
        create role service_role nologin bypassrls;
    end if;
    -- The Django layer runs as the current database user and later does
    -- `set local role authenticated`, so it must be a member of these roles.
    execute format('grant anon, authenticated, service_role to %I', session_user);
end $$;

-- ---------------------------------------------------------------------------
-- Schemas
-- ---------------------------------------------------------------------------
create schema if not exists auth;
create schema if not exists extensions;
create schema if not exists cron;

-- ---------------------------------------------------------------------------
-- Extensions (pgcrypto + fuzzystrmatch, installed into the extensions schema
-- exactly as Supabase does). gen_random_uuid() is built into postgres >= 13.
-- ---------------------------------------------------------------------------
create extension if not exists pgcrypto with schema extensions;
create extension if not exists fuzzystrmatch with schema extensions;

-- ---------------------------------------------------------------------------
-- auth.users / auth.sessions
--
-- Only the columns the legacy migrations, tests/*.sql and the Django import
-- command actually read or write are present. Tests insert (id, email) or
-- (id, instance_id, aud, role, email, encrypted_password, email_confirmed_at,
-- created_at, updated_at); import_legacy_snapshot reads email,
-- encrypted_password, email_confirmed_at, deleted_at.
-- ---------------------------------------------------------------------------
create table if not exists auth.users (
    id uuid primary key,
    instance_id uuid,
    aud text,
    role text,
    email text,
    encrypted_password text,
    email_confirmed_at timestamptz,
    deleted_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    raw_app_meta_data jsonb not null default '{}'::jsonb,
    raw_user_meta_data jsonb not null default '{}'::jsonb
);

-- GoTrue token columns and identities, written by supabase/seed.sql (load_seed).
alter table auth.users
    add column if not exists confirmation_token text,
    add column if not exists email_change text,
    add column if not exists email_change_token_new text,
    add column if not exists recovery_token text;

create table if not exists auth.identities (
    id uuid primary key default gen_random_uuid(),
    provider_id text not null,
    user_id uuid not null references auth.users(id) on delete cascade,
    identity_data jsonb not null,
    provider text not null,
    last_sign_in_at timestamptz,
    created_at timestamptz,
    updated_at timestamptz,
    unique (provider_id, provider)
);

create table if not exists auth.sessions (
    id uuid primary key,
    user_id uuid not null references auth.users(id) on delete cascade,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    not_after timestamptz
);

-- ---------------------------------------------------------------------------
-- auth.jwt() / auth.uid() / auth.role()
--
-- Read request.jwt.claims the same way Supabase does, with the GoTrue-style
-- request.jwt.claim.* settings as a fallback for direct Supabase clients.
-- ---------------------------------------------------------------------------
create or replace function auth.jwt() returns jsonb
language sql stable
as $$
    select coalesce(
        nullif(current_setting('request.jwt.claim', true), ''),
        nullif(current_setting('request.jwt.claims', true), '')
    )::jsonb
$$;

create or replace function auth.uid() returns uuid
language sql stable
as $$
    select coalesce(
        nullif(current_setting('request.jwt.claim.sub', true), ''),
        (nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'sub')
    )::uuid
$$;

create or replace function auth.role() returns text
language sql stable
as $$
    select coalesce(
        nullif(current_setting('request.jwt.claim.role', true), ''),
        (nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'role')
    )
$$;

-- ---------------------------------------------------------------------------
-- cron.schedule stub
--
-- postgres:17-alpine does not ship pg_cron, so the legacy migration
-- `create extension if not exists pg_cron` would fail and its
-- `select cron.schedule(...)` call needs a target. If pg_cron happens to be
-- installed (e.g. a Supabase postgres image) we keep the real one; otherwise
-- we install a no-op schedule that returns a bigint. Scheduled work moves to
-- Django management commands in phase 6.
-- ---------------------------------------------------------------------------
do $$
begin
    begin
        create extension if not exists pg_cron;
    exception when others then
        create or replace function cron.schedule(job_name text, schedule text, command text)
        returns bigint
        language sql
        as $fn$ select 0::bigint $fn$;
    end;
end $$;
