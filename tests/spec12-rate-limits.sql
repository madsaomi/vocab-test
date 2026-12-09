begin;
-- SPEC §12: rate limiting is mandatory. It is enforced in the database, so it holds across Next.js
-- instances and for direct PostgREST calls. Each student write RPC counts calls per user and fixed
-- window; the call after the configured limit raises SQLSTATE P0429 'rate_limited' and changes nothing,
-- while other users keep working. Every case runs in this one transaction, so now() and therefore the
-- window stay the same. Each case is its own statement after the fixture block, so a run with
-- ON_ERROR_ROLLBACK=on shows every failing case separately. Everything is rolled back.

create function pg_temp.now_ms() returns bigint language sql volatile
as $$ select (extract(epoch from clock_timestamp()) * 1000)::bigint $$;

create function pg_temp.sign_attempt(learner uuid, p_kind text, p_session uuid, p_round integer,
  p_question integer, p_attempt integer, p_status text, p_confidence numeric, p_reason text,
  p_provider text, p_model text, p_issued_at bigint)
returns text language sql stable as $$
  select encode(extensions.hmac(
    convert_to('pronunciation-attempt-v1' || E'\n' || learner::text || E'\n' || p_kind
      || E'\n' || p_session::text || E'\n' || p_round::text || E'\n' || p_question::text
      || E'\n' || p_attempt::text || E'\n' || p_status
      || E'\n' || coalesce(round(p_confidence, 3)::text, '')
      || E'\n' || encode(convert_to(p_provider, 'UTF8'), 'hex')
      || E'\n' || encode(convert_to(p_model, 'UTF8'), 'hex')
      || E'\n' || encode(convert_to(coalesce(p_reason, ''), 'UTF8'), 'hex')
      || E'\n' || p_issued_at::text, 'UTF8'),
    convert_to((select s.value from private.app_secrets s where s.name = 'pronunciation_signing_secret'), 'UTF8'),
    'sha256'), 'hex')
$$;

create function pg_temp.sign_word(learner uuid, p_kind text, p_session uuid, p_round integer,
  p_question integer, p_issued_at bigint)
returns text language sql stable as $$
  select encode(extensions.hmac(
    convert_to('pronunciation-word-v1' || E'\n' || learner::text || E'\n' || p_kind
      || E'\n' || p_session::text || E'\n' || p_round::text || E'\n' || p_question::text
      || E'\n' || 'expected_word' || E'\n' || p_issued_at::text, 'UTF8'),
    convert_to((select s.value from private.app_secrets s where s.name = 'pronunciation_signing_secret'), 'UTF8'),
    'sha256'), 'hex')
$$;

create temp table spec12_ids (name text primary key, id uuid not null);
create function pg_temp.fixture(p_name text) returns uuid language sql stable
as $$ select f.id from spec12_ids f where f.name = p_name $$;

create function pg_temp.act_as(p_learner text) returns void language plpgsql as $$
begin
  perform set_config('request.jwt.claims', jsonb_build_object(
    'sub', pg_temp.fixture(p_learner), 'session_id', pg_temp.fixture(p_learner || '_session'),
    'role', 'authenticated')::text, true);
end $$;

-- Sets one limit directly (the admin RPC is tested separately) so each case needs only a few calls.
create function pg_temp.set_limit(p_bucket text, p_max integer) returns void language plpgsql as $$
begin
  update public.rate_limit_settings s set max_calls = p_max where s.bucket = p_bucket;
  if not found then raise exception 'FAIL setup: no rate limit setting %', p_bucket; end if;
end $$;

-- Runs one call of the named limited operation for the current learner; returns 'ok' or SQLSTATE:message.
create function pg_temp.call_limited(p_kind text, p_learner text, p_seq integer) returns text
language plpgsql as $$
declare
  learner uuid := pg_temp.fixture(p_learner);
  issued bigint := pg_temp.now_ms();
  check_target uuid := pg_temp.fixture(p_learner || '_check');
  followup_target uuid := pg_temp.fixture(p_learner || '_followup');
  review_target uuid := pg_temp.fixture(p_learner || '_review');
  used integer;
begin
  if p_kind = 'check_step' then
    perform public.advance_assignment_check(check_target, 99, 'next');           -- not the current question: no-op
  elsif p_kind = 'followup_step' then
    perform public.advance_assignment_followup(followup_target, 99, 99, 'next'); -- not the current round: no-op
  elsif p_kind = 'review_step' then
    perform public.advance_review_session(review_target, 99, 'next');           -- not the current question: no-op
  elsif p_kind = 'review_start' then
    perform public.start_review_session();                                      -- returns the active session
  elsif p_kind = 'daily_work' then
    perform public.my_daily_work();
  elsif p_kind = 'pronunciation_context' then
    perform public.pronunciation_question_context('check', check_target, 0, 1);
  elsif p_kind = 'pronunciation_word' then
    perform public.pronunciation_expected_word('check', check_target, 0, 1,
      pg_temp.sign_word(learner, 'check', check_target, 0, 1, issued), issued);
  elsif p_kind = 'pronunciation_attempt' then
    select count(*)::integer + 1 into used from public.pronunciation_results r
      where r.student_id = learner and r.session_id = check_target and r.question = 1;
    perform public.record_pronunciation_attempt('check', check_target, 0, 1, 'issue', 0.4, 'pronunciation_issue',
      'mock', 'mock-v1',
      pg_temp.sign_attempt(learner, 'check', check_target, 0, 1, used, 'issue', 0.4, 'pronunciation_issue',
        'mock', 'mock-v1', issued), issued);
  elsif p_kind = 'focus_event' then
    perform public.record_focus_event('check', check_target, 0, 1, 'question', 'active_tick',
      now(), now() + interval '15 seconds', 15000, p_kind || '-' || p_learner || '-' || p_seq);
  else
    raise exception 'FAIL setup: unknown kind %', p_kind;
  end if;
  return 'ok';
exception when others then
  return sqlstate || ':' || sqlerrm;
end $$;

-- Asserts: limit N calls pass, call N+1 raises P0429 for this learner, the other learner is unaffected.
create function pg_temp.expect_limit(p_kind text, p_limit integer) returns void language plpgsql as $$
declare
  outcome text;
begin
  perform pg_temp.set_limit(p_kind, p_limit);
  perform pg_temp.act_as('bob');
  for i in 1..p_limit loop
    outcome := pg_temp.call_limited(p_kind, 'bob', i);
    if outcome <> 'ok' then raise exception 'FAIL %: call % of % was refused: %', p_kind, i, p_limit, outcome; end if;
  end loop;
  outcome := pg_temp.call_limited(p_kind, 'bob', p_limit + 1);
  if outcome is distinct from 'P0429:rate_limited' then
    raise exception 'FAIL %: call % (limit %) was not rate limited: %', p_kind, p_limit + 1, p_limit, outcome;
  end if;
  outcome := pg_temp.call_limited(p_kind, 'bob', p_limit + 2);
  if outcome is distinct from 'P0429:rate_limited' then
    raise exception 'FAIL %: a refused call reopened the window: %', p_kind, outcome;
  end if;
  perform pg_temp.act_as('alice');
  outcome := pg_temp.call_limited(p_kind, 'alice', 1);
  if outcome <> 'ok' then raise exception 'FAIL %: another learner was affected: %', p_kind, outcome; end if;
end $$;

do $$
declare
  admin_id uuid := '00000000-0000-4000-8000-000000000005';
  today date := (now() at time zone 'Asia/Tashkent')::date;
  learner uuid;
  learner_name text;
  group_id uuid;
  batch uuid;
  sense uuid;
  version_id uuid;
  check_target uuid;
  followup_target uuid;
  review_target uuid;
begin
  foreach learner_name in array array['alice', 'bob'] loop
    learner := case learner_name when 'alice' then '00000000-0000-4000-8000-000000000001'::uuid
      else '00000000-0000-4000-8000-000000000002'::uuid end;
    delete from private.rate_limit_counters where user_id = learner;
    group_id := gen_random_uuid();
    check_target := gen_random_uuid();
    followup_target := gen_random_uuid();
    review_target := gen_random_uuid();
    insert into spec12_ids values (learner_name, learner), (learner_name || '_session', gen_random_uuid()),
      (learner_name || '_check', check_target), (learner_name || '_followup', followup_target),
      (learner_name || '_review', review_target);
    insert into auth.sessions(id, user_id) values (pg_temp.fixture(learner_name || '_session'), learner);
    insert into public.groups(id, name, level, starts_on) values (group_id, 'SPEC 12 limits ' || learner_name, 'Fixture', today - 2);
    insert into public.enrollments(group_id, student_id, enrolled_on) values (group_id, learner, today - 2);
    insert into public.vocabulary_imports(owner_id, file_hash, rows, committed_at)
      values (admin_id, md5(group_id::text) || md5(group_id::text), '[]', now()) returning id into batch;
    insert into public.word_senses(word_key, sense_key) values (group_id || '-1', 'fixture') returning id into sense;
    insert into public.word_versions(sense_id, version, import_id, content) values
      (sense, 1, batch, jsonb_build_object('word', 'limit' || learner_name, 'translation', 'Лимит',
        'audio', 'https://example.test/limit.mp3', 'unit', 'Unit 1', 'level', 'Fixture', 'day', 1))
      returning id into version_id;

    -- Check in progress, question 1 waiting for the oral attempt.
    insert into public.assignments(id, student_id, group_id, assigned_on, study_day, deadline_at)
      values (check_target, learner, group_id, today, 2, (today + 1)::timestamp at time zone 'Asia/Tashkent');
    insert into public.assignment_items(assignment_id, position, word_version_id) values (check_target, 1, version_id);
    insert into public.assignment_checks(assignment_id, current_question) values (check_target, 1);
    insert into public.assignment_check_questions(assignment_id, question, item_position,
      raw_answer, normalized_answer, verdict, answered_at)
      values (check_target, 1, 1, 'limit', 'limit', 'incorrect', now());

    -- Finished, failed check: follow-up available.
    insert into public.assignments(id, student_id, group_id, assigned_on, study_day, deadline_at)
      values (followup_target, learner, group_id, today - 1, 1, today::timestamp at time zone 'Asia/Tashkent');
    insert into public.assignment_items(assignment_id, position, word_version_id) values (followup_target, 1, version_id);
    insert into public.assignment_checks(assignment_id, current_question, finished_at) values (followup_target, 1, now());
    insert into public.assignment_check_questions(assignment_id, question, item_position, raw_answer,
      normalized_answer, verdict, answered_at, pronunciation_status, pronunciation_reason, pronunciation_recorded_at)
      values (followup_target, 1, 1, 'x', 'x', 'incorrect', now(), 'unavailable', 'provider_not_configured', now());

    -- Active review session.
    insert into public.review_sessions(id, student_id, current_question) values (review_target, learner, 1);
    insert into public.review_session_questions(session_id, question, word_version_id, presented_at)
      values (review_target, 1, version_id, now());
  end loop;
end $$;

-- Defaults exist for every bucket, with the documented values.
do $$
declare
  expected jsonb := '{"check_step": [240, 60], "followup_step": [240, 60], "review_step": [240, 60],
    "review_start": [20, 60], "daily_work": [60, 60], "pronunciation_context": [60, 60],
    "pronunciation_word": [30, 60], "pronunciation_attempt": [30, 60], "focus_event": [120, 60],
    "focus_events_per_session": [5000, null]}';
  actual jsonb;
begin
  if to_regclass('public.rate_limit_settings') is null then
    raise exception 'FAIL settings: public.rate_limit_settings does not exist';
  end if;
  select jsonb_object_agg(s.bucket, jsonb_build_array(s.max_calls, s.window_seconds)) into actual
    from public.rate_limit_settings s;
  if actual is distinct from expected then
    raise exception 'FAIL settings: defaults differ: %', actual;
  end if;
end $$;

-- N+1-th call in a window raises P0429 per RPC type; the other learner is unaffected.
select pg_temp.expect_limit('check_step', 3);
select pg_temp.expect_limit('followup_step', 3);
select pg_temp.expect_limit('review_step', 3);
select pg_temp.expect_limit('review_start', 3);
select pg_temp.expect_limit('daily_work', 2);
select pg_temp.expect_limit('pronunciation_context', 3);
select pg_temp.expect_limit('pronunciation_word', 3);
select pg_temp.expect_limit('pronunciation_attempt', 2);
select pg_temp.expect_limit('focus_event', 3);

-- The refused calls had no effect: two signed attempts and three focus events (+1 for Alice each) only.
do $$
begin
  if (select count(*) from public.pronunciation_results r where r.session_id = pg_temp.fixture('bob_check')) <> 2 then
    raise exception 'FAIL pronunciation_attempt: a refused call recorded an attempt';
  end if;
  if (select count(*) from public.focus_events e where e.session_id = pg_temp.fixture('bob_check')) <> 3 then
    raise exception 'FAIL focus_event: a refused call recorded an event';
  end if;
end $$;

-- The default limit (not a lowered one) also applies: 120 focus events pass, the 121st is refused.
do $$
declare
  outcome text;
begin
  perform pg_temp.act_as('alice');
  update public.rate_limit_settings s set max_calls = 120 where s.bucket = 'focus_event';
  delete from public.focus_events e where e.student_id = pg_temp.fixture('alice');
  delete from private.rate_limit_counters c where c.user_id = pg_temp.fixture('alice') and c.bucket = 'focus_event';
  for i in 1..120 loop
    outcome := pg_temp.call_limited('focus_event', 'alice', 1000 + i);
    if outcome <> 'ok' then raise exception 'FAIL focus_event default: call % refused: %', i, outcome; end if;
  end loop;
  outcome := pg_temp.call_limited('focus_event', 'alice', 2000);
  if outcome is distinct from 'P0429:rate_limited' then
    raise exception 'FAIL focus_event default: the 121st call was not limited: %', outcome;
  end if;
end $$;

-- Focus events are also capped per session, independently of the per-minute bucket.
do $$
declare
  outcome text;
begin
  perform pg_temp.act_as('bob');
  update public.rate_limit_settings s set max_calls = 1000 where s.bucket = 'focus_event';
  update public.rate_limit_settings s set max_calls = 5 where s.bucket = 'focus_events_per_session';
  for i in 4..5 loop
    outcome := pg_temp.call_limited('focus_event', 'bob', 100 + i);
    if outcome <> 'ok' then raise exception 'FAIL focus session cap: event % refused: %', i, outcome; end if;
  end loop;
  outcome := pg_temp.call_limited('focus_event', 'bob', 200);
  if outcome is distinct from 'P0429:rate_limited' then
    raise exception 'FAIL focus session cap: event 6 of a 5-event session was accepted: %', outcome;
  end if;
  if (select count(*) from public.focus_events e where e.session_id = pg_temp.fixture('bob_check')) <> 5 then
    raise exception 'FAIL focus session cap: wrong number of stored events';
  end if;
  -- Another session of the same learner has its own cap.
  perform public.record_focus_event('review', pg_temp.fixture('bob_review'), 0, 1, 'question', 'active_tick',
    now(), now(), 0, 'other-session');
end $$;

-- An earlier window does not count, and stale windows of the bucket are cleaned up.
do $$
declare
  outcome text;
begin
  perform pg_temp.act_as('alice');
  perform pg_temp.set_limit('review_step', 2);
  delete from private.rate_limit_counters c where c.user_id = pg_temp.fixture('alice') and c.bucket = 'review_step';
  insert into private.rate_limit_counters(user_id, bucket, window_start, calls)
    values (pg_temp.fixture('alice'), 'review_step', now() - interval '1 hour', 1000);
  outcome := pg_temp.call_limited('review_step', 'alice', 1);
  if outcome <> 'ok' then raise exception 'FAIL window: a past window blocked the call: %', outcome; end if;
  if exists (select 1 from private.rate_limit_counters c where c.user_id = pg_temp.fixture('alice')
      and c.bucket = 'review_step' and c.window_start < now() - interval '1 minute') then
    raise exception 'FAIL window: stale counter rows were not removed';
  end if;
end $$;

-- Limits are configurable by an administrator only, through RPCs; API roles cannot touch the tables.
do $$
declare
  admin_id uuid := '00000000-0000-4000-8000-000000000005';
  admin_session uuid := gen_random_uuid();
  settings jsonb;
begin
  perform pg_temp.act_as('bob');
  begin
    perform public.get_rate_limit_settings();
    raise exception 'FAIL admin: a student read the rate limit settings';
  exception when insufficient_privilege then null;
  end;
  begin
    perform public.update_rate_limit_setting('check_step', 100000, 1);
    raise exception 'FAIL admin: a student changed a rate limit';
  exception when insufficient_privilege then null;
  end;

  insert into auth.sessions(id, user_id) values (admin_session, admin_id);
  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', admin_id, 'session_id', admin_session, 'role', 'authenticated')::text, true);
  perform public.update_rate_limit_setting('check_step', 90, 30);
  settings := public.get_rate_limit_settings();
  if not settings @> '[{"bucket": "check_step", "max_calls": 90, "window_seconds": 30}]' then
    raise exception 'FAIL admin: update not visible: %', settings;
  end if;
  if not exists (select 1 from public.audit_logs l where l.relation_name = 'rate_limit_settings'
      and l.actor_id = admin_id) then
    raise exception 'FAIL admin: the change was not audited';
  end if;
  begin
    perform public.update_rate_limit_setting('check_step', 0, 30);
    raise exception 'FAIL admin: a zero limit was accepted';
  exception when invalid_parameter_value then null;
  end;
  begin
    perform public.update_rate_limit_setting('focus_events_per_session', 100, 60);
    raise exception 'FAIL admin: the per-session cap accepted a window';
  exception when invalid_parameter_value then null;
  end;
  begin
    perform public.update_rate_limit_setting('no_such_bucket', 10, 60);
    raise exception 'FAIL admin: an unknown bucket was accepted';
  exception when invalid_parameter_value then null;
  end;

  if has_table_privilege('authenticated', 'public.rate_limit_settings', 'select')
    or has_table_privilege('authenticated', 'private.rate_limit_counters', 'select')
    or has_table_privilege('anon', 'private.rate_limit_counters', 'select')
    or has_function_privilege('authenticated', 'private.enforce_rate_limit(text)', 'execute')
    or has_function_privilege('anon', 'private.enforce_rate_limit(text)', 'execute') then
    raise exception 'FAIL grants: API roles can reach rate limit internals';
  end if;
end $$;
rollback;
