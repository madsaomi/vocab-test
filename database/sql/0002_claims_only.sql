-- auth.jwt()/uid()/role() read only request.jwt.claims, which legacy.rpc sets per transaction.
-- The GoTrue-style request.jwt.claim[.sub|.role] fallbacks are dropped: any SQL running as
-- `authenticated` can set those GUCs, and they took precedence, so they could forge auth.uid().
create or replace function auth.jwt() returns jsonb
language sql stable
as $$ select nullif(current_setting('request.jwt.claims', true), '')::jsonb $$;

create or replace function auth.uid() returns uuid
language sql stable
as $$ select (nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'sub')::uuid $$;

create or replace function auth.role() returns text
language sql stable
as $$ select nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'role' $$;
