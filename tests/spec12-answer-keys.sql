begin;
-- SPEC §5/§12: the correct spelling and the reference audio of the current or a future question must not
-- reach the learner before the first oral attempt completes (or 'unavailable' is recorded). SPEC §8: no
-- answer keys of future questions on the client.
-- Each case is its own statement after one fixture block, so a run with ON_ERROR_ROLLBACK=on shows every
-- failing case separately. Everything is rolled back.

create function pg_temp.now_ms() returns bigint language sql volatile
as $$ select (extract(epoch from clock_timestamp()) * 1000)::bigint $$;

-- Re-implements the canonical expected-word request that src/server/pronunciation-canonical.ts signs
-- (canonicalPronunciationWordRequest), so a format drift on the SQL side fails here.
create function pg_temp.sign_word(learner uuid, p_kind text, p_session uuid, p_round integer,
  p_question integer, p_issued_at bigint, p_secret text default null)
returns text language sql stable as $$
  select encode(extensions.hmac(
    convert_to('pronunciation-word-v1' || E'\n' || learner::text || E'\n' || p_kind
      || E'\n' || p_session::text || E'\n' || p_round::text || E'\n' || p_question::text
      || E'\n' || 'expected_word' || E'\n' || p_issued_at::text, 'UTF8'),
    convert_to(coalesce(p_secret, (select s.value from private.app_secrets s
      where s.name = 'pronunciation_signing_secret')), 'UTF8'),
    'sha256'), 'hex')
$$;

-- The attempt signature (pronunciation-attempt-v1) for the same question must not unlock the word.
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

create temp table spec12_ids (name text primary key, id uuid not null);
create function pg_temp.fixture(p_name text) returns uuid language sql stable
as $$ select f.id from spec12_ids f where f.name = p_name $$;

create function pg_temp.act_as(p_learner text) returns void language plpgsql as $$
begin
  perform set_config('request.jwt.claims', jsonb_build_object(
    'sub', pg_temp.fixture(p_learner), 'session_id', pg_temp.fixture(p_learner || '_session'),
    'role', 'authenticated')::text, true);
end $$;

-- Calls the word RPC and returns the SQLSTATE and message it raised ('ok:<word>' on success).
create function pg_temp.try_word(p_kind text, p_session uuid, p_round integer, p_question integer,
  p_signature text, p_issued_at bigint)
returns text language plpgsql as $$
declare
  result text;
begin
  result := public.pronunciation_expected_word(p_kind, p_session, p_round, p_question, p_signature, p_issued_at);
  return 'ok:' || coalesce(result, '<null>');
exception when others then
  return sqlstate || ':' || sqlerrm;
end $$;

do $$
declare
  alice uuid := '00000000-0000-4000-8000-000000000001';
  bob uuid := '00000000-0000-4000-8000-000000000002';
  admin_id uuid := '00000000-0000-4000-8000-000000000005';
  group_id uuid := gen_random_uuid();
  current_assignment uuid := gen_random_uuid();
  old_assignment uuid := gen_random_uuid();
  finished_review uuid := gen_random_uuid();
  active_review uuid := gen_random_uuid();
  today date := (now() at time zone 'Asia/Tashkent')::date;
  batch uuid;
  sense uuid;
  versions uuid[] := '{}';
  words text[] := array['kestrel', 'heron', 'osprey', 'plover'];
  prompts text[] := array['Пустельга', 'Цапля', 'Скопа', 'Ржанка'];
begin
  insert into spec12_ids values ('alice', alice), ('bob', bob),
    ('alice_session', gen_random_uuid()), ('bob_session', gen_random_uuid()),
    ('current_assignment', current_assignment), ('old_assignment', old_assignment),
    ('finished_review', finished_review), ('active_review', active_review);
  insert into auth.sessions(id, user_id)
    select f.id, case f.name when 'alice_session' then alice else bob end
    from spec12_ids f where f.name in ('alice_session', 'bob_session');

  insert into public.groups(id, name, level, starts_on) values (group_id, 'SPEC 12 answer keys', 'Fixture', today - 5);
  insert into public.enrollments(group_id, student_id, enrolled_on) values (group_id, bob, today - 5);
  insert into public.vocabulary_imports(owner_id, file_hash, rows, committed_at)
    values (admin_id, md5(group_id::text) || md5(group_id::text), '[]', now()) returning id into batch;
  for i in 1..4 loop
    insert into public.word_senses(word_key, sense_key) values (group_id || '-' || i, 'fixture') returning id into sense;
    insert into public.word_versions(sense_id, version, import_id, content) values
      (sense, 1, batch, jsonb_build_object('word', words[i], 'translation', prompts[i],
        'audio', 'https://example.test/' || words[i] || '.mp3', 'unit', 'Unit 1', 'level', 'Fixture', 'day', 1))
      returning id into sense;
    versions := versions || sense;
  end loop;

  -- Current assignment: check in progress, question 1 written and waiting for the oral attempt,
  -- question 2 not answered yet.
  insert into public.assignments(id, student_id, group_id, assigned_on, study_day, deadline_at)
    values (current_assignment, bob, group_id, today, 2, (today + 1)::timestamp at time zone 'Asia/Tashkent');
  insert into public.assignment_items(assignment_id, position, word_version_id)
    values (current_assignment, 1, versions[1]), (current_assignment, 2, versions[2]);
  insert into public.assignment_checks(assignment_id, current_question) values (current_assignment, 1);
  insert into public.assignment_check_questions(assignment_id, question, item_position,
    raw_answer, normalized_answer, verdict, answered_at)
    values (current_assignment, 1, 1, 'kestrl', 'kestrl', 'incorrect', now());
  insert into public.assignment_check_questions(assignment_id, question, item_position)
    values (current_assignment, 2, 2);

  -- Old assignment, completed days ago: both words were missed in its first check.
  insert into public.assignments(id, student_id, group_id, assigned_on, study_day, deadline_at, completed_at)
    values (old_assignment, bob, group_id, today - 3, 1, (today - 2)::timestamp at time zone 'Asia/Tashkent', now());
  insert into public.assignment_items(assignment_id, position, word_version_id)
    values (old_assignment, 1, versions[3]), (old_assignment, 2, versions[4]);
  insert into public.assignment_checks(assignment_id, current_question, finished_at) values (old_assignment, 2, now());
  insert into public.assignment_check_questions(assignment_id, question, item_position, raw_answer,
    normalized_answer, verdict, answered_at, pronunciation_status, pronunciation_reason, pronunciation_recorded_at)
    values (old_assignment, 1, 1, 'ospray', 'ospray', 'incorrect', now(), 'unavailable', 'provider_not_configured', now()),
      (old_assignment, 2, 2, 'plower', 'plower', 'incorrect', now(), 'unavailable', 'provider_not_configured', now());

  -- An earlier, finished review session missed 'osprey'; the active one asks it again as question 1.
  insert into public.review_sessions(id, student_id, current_question, finished_at) values (finished_review, bob, 1, now());
  insert into public.review_session_questions(session_id, question, word_version_id, presented_at, raw_answer,
    normalized_answer, verdict, answered_at, response_ms, pronunciation_status, pronunciation_reason, pronunciation_recorded_at)
    values (finished_review, 1, versions[3], now(), 'ospry', 'ospry', 'incorrect', now(), 900,
      'unavailable', 'provider_not_configured', now());
  insert into public.review_sessions(id, student_id, current_question) values (active_review, bob, 1);
  insert into public.review_session_questions(session_id, question, word_version_id, presented_at)
    values (active_review, 1, versions[3], now());
end $$;

-- 1. The student-callable context no longer carries the spelling (it still restores the step).
do $$
declare ctx jsonb;
begin
  perform pg_temp.act_as('bob');
  ctx := public.pronunciation_question_context('check', pg_temp.fixture('current_assignment'), 0, 1);
  if ctx ? 'word' or ctx::text like '%kestrel%' then
    raise exception 'FAIL context: the student receives the correct spelling before an oral attempt: %', ctx;
  end if;
  if ctx->>'attempts_used' is distinct from '0' or ctx->>'max_attempts' is distinct from '4'
    or ctx->>'issue_recorded' is distinct from 'false' or ctx->>'audio' is not null then
    raise exception 'FAIL context: step restore fields changed: %', ctx;
  end if;
end $$;

-- 2. The expected word is released only against a fresh server signature for this learner and question.
do $$
declare
  target uuid := pg_temp.fixture('current_assignment');
  bob uuid := pg_temp.fixture('bob');
  issued bigint := pg_temp.now_ms();
  outcome text;
begin
  perform pg_temp.act_as('bob');
  outcome := pg_temp.try_word('check', target, 0, 1, null, null);
  if outcome is distinct from '42501:pronunciation_word_signature_invalid' then
    raise exception 'FAIL word: missing signature was not rejected: %', outcome;
  end if;
  outcome := pg_temp.try_word('check', target, 0, 1, null, issued);
  if outcome is distinct from '42501:pronunciation_word_signature_invalid' then
    raise exception 'FAIL word: null signature was not rejected: %', outcome;
  end if;
  outcome := pg_temp.try_word('check', target, 0, 1, repeat('0', 64), issued);
  if outcome is distinct from '42501:pronunciation_word_signature_invalid' then
    raise exception 'FAIL word: invented signature was not rejected: %', outcome;
  end if;
  outcome := pg_temp.try_word('check', target, 0, 1,
    pg_temp.sign_word(bob, 'check', target, 0, 1, issued, 'not-the-server-secret-not-the-server-secret'), issued);
  if outcome is distinct from '42501:pronunciation_word_signature_invalid' then
    raise exception 'FAIL word: signature from another key was accepted: %', outcome;
  end if;
  outcome := pg_temp.try_word('check', target, 0, 1,
    pg_temp.sign_word(pg_temp.fixture('alice'), 'check', target, 0, 1, issued), issued);
  if outcome is distinct from '42501:pronunciation_word_signature_invalid' then
    raise exception 'FAIL word: signature of another learner was accepted: %', outcome;
  end if;
  outcome := pg_temp.try_word('check', target, 0, 1, pg_temp.sign_word(bob, 'check', target, 0, 2, issued), issued);
  if outcome is distinct from '42501:pronunciation_word_signature_invalid' then
    raise exception 'FAIL word: signature for another question was accepted: %', outcome;
  end if;
  outcome := pg_temp.try_word('check', target, 0, 1, pg_temp.sign_word(bob, 'review', target, 0, 1, issued), issued);
  if outcome is distinct from '42501:pronunciation_word_signature_invalid' then
    raise exception 'FAIL word: signature for another session kind was accepted: %', outcome;
  end if;
  outcome := pg_temp.try_word('check', target, 0, 1, pg_temp.sign_word(bob, 'check', target, 0, 1, issued), issued + 1);
  if outcome is distinct from '42501:pronunciation_word_signature_invalid' then
    raise exception 'FAIL word: signature with a changed issued_at was accepted: %', outcome;
  end if;
  outcome := pg_temp.try_word('check', target, 0, 1,
    pg_temp.sign_attempt(bob, 'check', target, 0, 1, 1, 'correct', 0.92, null, 'mock', 'mock-v1', issued), issued);
  if outcome is distinct from '42501:pronunciation_word_signature_invalid' then
    raise exception 'FAIL word: an attempt signature unlocked the word: %', outcome;
  end if;

  issued := pg_temp.now_ms() - 2 * 60 * 1000;
  outcome := pg_temp.try_word('check', target, 0, 1, pg_temp.sign_word(bob, 'check', target, 0, 1, issued), issued);
  if outcome is distinct from '42501:pronunciation_word_signature_expired' then
    raise exception 'FAIL word: a two-minute-old signature was accepted: %', outcome;
  end if;
  issued := pg_temp.now_ms() + 60 * 1000;
  outcome := pg_temp.try_word('check', target, 0, 1, pg_temp.sign_word(bob, 'check', target, 0, 1, issued), issued);
  if outcome is distinct from '42501:pronunciation_word_signature_expired' then
    raise exception 'FAIL word: a future-dated signature was accepted: %', outcome;
  end if;

  -- Fresh valid signature: the server gets the word for the provider.
  issued := pg_temp.now_ms();
  outcome := pg_temp.try_word('check', target, 0, 1, upper(pg_temp.sign_word(bob, 'check', target, 0, 1, issued)), issued);
  if outcome is distinct from 'ok:kestrel' then
    raise exception 'FAIL word: a valid server signature did not return the word: %', outcome;
  end if;

  -- Valid signature, but question 2 is not the current one waiting for its oral attempt.
  outcome := pg_temp.try_word('check', target, 0, 2, pg_temp.sign_word(bob, 'check', target, 0, 2, issued), issued);
  if outcome is distinct from '42501:insufficient_privilege' then
    raise exception 'FAIL word: a future question''s word was released: %', outcome;
  end if;

  -- Another learner with a correctly signed request for themselves cannot read Bob's question.
  perform pg_temp.act_as('alice');
  outcome := pg_temp.try_word('check', target, 0, 1,
    pg_temp.sign_word(pg_temp.fixture('alice'), 'check', target, 0, 1, issued), issued);
  if outcome is distinct from '42501:insufficient_privilege' then
    raise exception 'FAIL word: another learner read the word: %', outcome;
  end if;
end $$;

-- 3. Fails closed without a secret; the signing helper is not reachable by API roles.
do $$
declare
  target uuid := pg_temp.fixture('current_assignment');
  issued bigint := pg_temp.now_ms();
  sig text;
  outcome text;
begin
  perform pg_temp.act_as('bob');
  sig := pg_temp.sign_word(pg_temp.fixture('bob'), 'check', target, 0, 1, issued);
  begin
    delete from private.app_secrets s where s.name = 'pronunciation_signing_secret';
    outcome := pg_temp.try_word('check', target, 0, 1, sig, issued);
    raise sqlstate 'ZZ001' using message = outcome;
  exception when sqlstate 'ZZ001' then
    outcome := sqlerrm;
  end;
  if outcome is distinct from '55000:pronunciation_signing_not_configured' then
    raise exception 'FAIL word: missing secret did not fail closed: %', outcome;
  end if;
  if to_regprocedure('private.pronunciation_word_signature(uuid,text,uuid,integer,integer,bigint)') is null then
    raise exception 'FAIL word: private.pronunciation_word_signature does not exist';
  end if;
  if has_function_privilege('authenticated', 'private.pronunciation_word_signature(uuid,text,uuid,integer,integer,bigint)', 'execute')
    or has_function_privilege('anon', 'private.pronunciation_word_signature(uuid,text,uuid,integer,integer,bigint)', 'execute') then
    raise exception 'FAIL word: API roles can compute expected-word signatures';
  end if;
  if has_function_privilege('anon', 'public.pronunciation_expected_word(text,uuid,integer,integer,text,bigint)', 'execute') then
    raise exception 'FAIL word: anon can call pronunciation_expected_word';
  end if;
end $$;

-- 4. Once the question is finalized (here: 'unavailable' recorded) the word function is closed, while the
-- regular feedback now shows the spelling.
do $$
declare
  target uuid := pg_temp.fixture('current_assignment');
  issued bigint := pg_temp.now_ms();
  outcome text;
  state jsonb;
begin
  perform pg_temp.act_as('bob');
  perform public.record_pronunciation_attempt('check', target, 0, 1, 'unavailable', null, 'mic_denied', 'client', 'none');
  outcome := pg_temp.try_word('check', target, 0, 1, pg_temp.sign_word(pg_temp.fixture('bob'), 'check', target, 0, 1, issued), issued);
  if outcome is distinct from '42501:insufficient_privilege' then
    raise exception 'FAIL word: the word function stayed open after the question was finalized: %', outcome;
  end if;
  state := public.read_assignment_check(target);
  if state->>'phase' is distinct from 'feedback' or state->>'expected' is distinct from 'kestrel' then
    raise exception 'FAIL flow: feedback after unavailable should show the spelling: %', state;
  end if;
end $$;

-- 5. Other paths during an active review session whose current question ('osprey') has no oral attempt yet:
-- old study cards and earlier result lists must not reveal it; other words stay visible.
do $$
declare
  old_assignment uuid := pg_temp.fixture('old_assignment');
  state jsonb;
begin
  perform pg_temp.act_as('bob');
  begin
    state := public.my_assignment_study(old_assignment);
    raise exception 'FAIL study: old study cards revealed a pending review word: %', state;
  exception when object_not_in_prerequisite_state then null;
  end;
end $$;

do $$
declare
  old_assignment uuid := pg_temp.fixture('old_assignment');
  state jsonb;
begin
  perform pg_temp.act_as('bob');
  state := public.read_assignment_check(old_assignment);
  if state->>'phase' is distinct from 'result' or state::text like '%osprey%'
    or state->'missed' @> '[{"expected": "plover"}]' is not true then
    raise exception 'FAIL check result: pending review word leaked or other words lost: %', state;
  end if;
  state := public.read_assignment_followup(old_assignment);
  if state->>'phase' is distinct from 'result' or state::text like '%osprey%'
    or state->'missed' @> '[{"expected": "plover"}]' is not true then
    raise exception 'FAIL followup result: pending review word leaked or other words lost: %', state;
  end if;
  state := public.read_review_session(pg_temp.fixture('finished_review'));
  if state->>'phase' is distinct from 'result' or state::text like '%osprey%' then
    raise exception 'FAIL review result: pending review word leaked from an earlier session: %', state;
  end if;
  state := public.read_review_session(pg_temp.fixture('active_review'));
  if state ?| array['expected', 'audio'] or state::text like '%osprey%' then
    raise exception 'FAIL review: the active question leaked its answer: %', state;
  end if;
end $$;

-- 6. After the oral step of that review question completes, the earlier materials open again.
do $$
declare
  active_review uuid := pg_temp.fixture('active_review');
  old_assignment uuid := pg_temp.fixture('old_assignment');
  state jsonb;
begin
  perform pg_temp.act_as('bob');
  perform public.advance_review_session(active_review, 1, 'write', 'osprey');
  begin
    perform public.my_assignment_study(old_assignment);
    raise exception 'FAIL study: cards opened after the written answer but before the oral step';
  exception when object_not_in_prerequisite_state then null;
  end;
  perform public.advance_review_session(active_review, 1, 'unavailable');
  state := public.my_assignment_study(old_assignment);
  if state is null or state::text not like '%osprey%' then
    raise exception 'FAIL study: cards did not reopen after the oral step: %', state;
  end if;
  state := public.read_assignment_check(old_assignment);
  if state->'missed' @> '[{"expected": "osprey"}]' is not true then
    raise exception 'FAIL check result: word stayed hidden after its oral step: %', state;
  end if;
end $$;
rollback;
