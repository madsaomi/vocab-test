begin;
-- Test helpers, dropped with the transaction. sign_attempt re-implements the canonical payload that
-- src/server/pronunciation-canonical.ts signs, so a format drift on the SQL side fails here.
create function pg_temp.sign_attempt(learner uuid, p_kind text, p_session uuid, p_round integer,
  p_question integer, p_attempt integer, p_status text, p_confidence numeric, p_reason text,
  p_provider text, p_model text, p_issued_at bigint, p_secret text default null)
returns text language plpgsql as $$
begin
  return encode(extensions.hmac(
    convert_to('pronunciation-attempt-v1' || E'\n' || learner::text || E'\n' || p_kind
      || E'\n' || p_session::text || E'\n' || p_round::text || E'\n' || p_question::text
      || E'\n' || p_attempt::text || E'\n' || p_status
      || E'\n' || coalesce(round(p_confidence, 3)::text, '')
      || E'\n' || encode(convert_to(p_provider, 'UTF8'), 'hex')
      || E'\n' || encode(convert_to(p_model, 'UTF8'), 'hex')
      || E'\n' || encode(convert_to(coalesce(p_reason, ''), 'UTF8'), 'hex')
      || E'\n' || p_issued_at::text, 'UTF8'),
    convert_to(coalesce(p_secret, (select s.value from private.app_secrets s
      where s.name = 'pronunciation_signing_secret')), 'UTF8'),
    'sha256'), 'hex');
end $$;

create function pg_temp.now_ms() returns bigint language sql volatile
as $$ select (extract(epoch from clock_timestamp()) * 1000)::bigint $$;

-- Records an attempt the way the Next.js route does: signed for the next attempt number, issued now.
create function pg_temp.record_signed(p_kind text, p_session uuid, p_round integer, p_question integer,
  p_status text, p_confidence numeric, p_reason text, p_provider text, p_model text)
returns jsonb language plpgsql as $$
declare
  attempt integer;
  issued bigint := pg_temp.now_ms();
begin
  select count(*)::integer + 1 into attempt from public.pronunciation_results r
  where r.student_id = auth.uid() and r.session_kind = p_kind and r.session_id = p_session
    and r.round_number = p_round and r.question = p_question;
  return public.record_pronunciation_attempt(p_kind, p_session, p_round, p_question, p_status,
    p_confidence, p_reason, p_provider, p_model,
    pg_temp.sign_attempt(auth.uid(), p_kind, p_session, p_round, p_question, attempt, p_status,
      p_confidence, p_reason, p_provider, p_model, issued),
    issued);
end $$;

-- Only the Next.js server, which holds PRONUNCIATION_SIGNING_SECRET, can record 'correct' or 'issue'.
-- A student calling the RPC directly through PostgREST with their own JWT must be rejected.
do $$
declare
  alice uuid := '00000000-0000-4000-8000-000000000001';
  bob uuid := '00000000-0000-4000-8000-000000000002';
  admin_id uuid := '00000000-0000-4000-8000-000000000005';
  bob_session uuid := gen_random_uuid();
  group_id uuid := gen_random_uuid();
  target_assignment uuid := gen_random_uuid();
  today date := (now() at time zone 'Asia/Tashkent')::date;
  batch uuid;
  sense uuid;
  version_id uuid;
  res jsonb;
  issued bigint;
  sig text;
  q_status text;
begin
  insert into auth.sessions(id, user_id) values (bob_session, bob);
  insert into public.groups(id, name, level, starts_on) values (group_id, 'Signed pronunciation group', 'Fixture', today - 1);
  insert into public.enrollments(group_id, student_id, enrolled_on) values (group_id, bob, today - 1);
  insert into public.assignments(id, student_id, group_id, assigned_on, study_day, deadline_at)
    values (target_assignment, bob, group_id, today, 1, (today + 1)::timestamp at time zone 'Asia/Tashkent');
  insert into public.vocabulary_imports(owner_id, file_hash, rows, committed_at)
    values (admin_id, md5(group_id::text) || md5(group_id::text), '[]', now()) returning id into batch;
  for i in 1..2 loop
    insert into public.word_senses(word_key, sense_key) values (group_id || '-' || i, 'fixture') returning id into sense;
    insert into public.word_versions(sense_id, version, import_id, content) values
      (sense, 1, batch, jsonb_build_object('word', 'signed' || i, 'translation', 'Подпись ' || i,
        'audio', 'https://example.test/signed' || i || '.mp3', 'unit', 'Unit 1', 'level', 'Fixture', 'day', 1))
      returning id into version_id;
    insert into public.assignment_items(assignment_id, position, word_version_id) values (target_assignment, i, version_id);
  end loop;
  insert into public.assignment_checks(assignment_id, current_question) values (target_assignment, 1);
  insert into public.assignment_check_questions(
    assignment_id, question, item_position, raw_answer, normalized_answer, verdict, answered_at
  ) select target_assignment, i, i, 'signed' || i, 'signed' || i, 'correct', now() from generate_series(1, 2) i;

  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', bob, 'session_id', bob_session, 'role', 'authenticated')::text, true);

  -- Forged unsigned 'correct' (the old 9-argument call a student can make through PostgREST)
  begin
    perform public.record_pronunciation_attempt('check', target_assignment, 0, 1, 'correct', 0.99, null, 'mock', 'mock-v1');
    raise exception 'Forged unsigned correct was accepted';
  exception when insufficient_privilege then
    if sqlerrm <> 'pronunciation_signature_invalid' then raise; end if;
  end;

  -- Forged unsigned 'issue'
  begin
    perform public.record_pronunciation_attempt('check', target_assignment, 0, 1, 'issue', 0.40, null, 'mock', 'mock-v1');
    raise exception 'Forged unsigned issue was accepted';
  exception when insufficient_privilege then
    if sqlerrm <> 'pronunciation_signature_invalid' then raise; end if;
  end;

  if not exists (select 1 from private.app_secrets s where s.name = 'pronunciation_signing_secret') then
    raise exception 'Dev signing secret missing: insert it as supabase/seed.sql does';
  end if;

  -- Signature made with another key
  issued := pg_temp.now_ms();
  sig := pg_temp.sign_attempt(bob, 'check', target_assignment, 0, 1, 1, 'correct', 0.92, null, 'mock', 'mock-v1',
    issued, 'not-the-server-secret-not-the-server-secret');
  begin
    perform public.record_pronunciation_attempt('check', target_assignment, 0, 1, 'correct', 0.92, null, 'mock', 'mock-v1', sig, issued);
    raise exception 'Signature from another key was accepted';
  exception when insufficient_privilege then
    if sqlerrm <> 'pronunciation_signature_invalid' then raise; end if;
  end;

  -- Signature whose payload was altered (signed 'issue', submitted as 'correct')
  sig := pg_temp.sign_attempt(bob, 'check', target_assignment, 0, 1, 1, 'issue', 0.40, null, 'mock', 'mock-v1', issued);
  begin
    perform public.record_pronunciation_attempt('check', target_assignment, 0, 1, 'correct', 0.40, null, 'mock', 'mock-v1', sig, issued);
    raise exception 'Signature for a different status was accepted';
  exception when insufficient_privilege then
    if sqlerrm <> 'pronunciation_signature_invalid' then raise; end if;
  end;

  -- Signature for another question
  sig := pg_temp.sign_attempt(bob, 'check', target_assignment, 0, 2, 1, 'correct', 0.92, null, 'mock', 'mock-v1', issued);
  begin
    perform public.record_pronunciation_attempt('check', target_assignment, 0, 1, 'correct', 0.92, null, 'mock', 'mock-v1', sig, issued);
    raise exception 'Signature for another question was accepted';
  exception when insufficient_privilege then
    if sqlerrm <> 'pronunciation_signature_invalid' then raise; end if;
  end;

  -- Signature issued to another learner
  sig := pg_temp.sign_attempt(alice, 'check', target_assignment, 0, 1, 1, 'correct', 0.92, null, 'mock', 'mock-v1', issued);
  begin
    perform public.record_pronunciation_attempt('check', target_assignment, 0, 1, 'correct', 0.92, null, 'mock', 'mock-v1', sig, issued);
    raise exception 'Signature of another learner was accepted';
  exception when insufficient_privilege then
    if sqlerrm <> 'pronunciation_signature_invalid' then raise; end if;
  end;

  -- Signature with a signed timestamp the caller changed
  sig := pg_temp.sign_attempt(bob, 'check', target_assignment, 0, 1, 1, 'correct', 0.92, null, 'mock', 'mock-v1', issued);
  begin
    perform public.record_pronunciation_attempt('check', target_assignment, 0, 1, 'correct', 0.92, null, 'mock', 'mock-v1', sig, issued + 1);
    raise exception 'Signature with a changed issued_at was accepted';
  exception when insufficient_privilege then
    if sqlerrm <> 'pronunciation_signature_invalid' then raise; end if;
  end;

  -- Expired: correctly signed six minutes ago
  issued := pg_temp.now_ms() - 6 * 60 * 1000;
  sig := pg_temp.sign_attempt(bob, 'check', target_assignment, 0, 1, 1, 'correct', 0.92, null, 'mock', 'mock-v1', issued);
  begin
    perform public.record_pronunciation_attempt('check', target_assignment, 0, 1, 'correct', 0.92, null, 'mock', 'mock-v1', sig, issued);
    raise exception 'Expired signature was accepted';
  exception when insufficient_privilege then
    if sqlerrm <> 'pronunciation_signature_expired' then raise; end if;
  end;

  -- Issued too far in the future (beyond 30 s of clock skew)
  issued := pg_temp.now_ms() + 60 * 1000;
  sig := pg_temp.sign_attempt(bob, 'check', target_assignment, 0, 1, 1, 'correct', 0.92, null, 'mock', 'mock-v1', issued);
  begin
    perform public.record_pronunciation_attempt('check', target_assignment, 0, 1, 'correct', 0.92, null, 'mock', 'mock-v1', sig, issued);
    raise exception 'Future-dated signature was accepted';
  exception when insufficient_privilege then
    if sqlerrm <> 'pronunciation_signature_expired' then raise; end if;
  end;

  -- Secret missing in the database: signed statuses fail closed (the delete is undone with the block)
  issued := pg_temp.now_ms();
  sig := pg_temp.sign_attempt(bob, 'check', target_assignment, 0, 1, 1, 'correct', 0.92, null, 'mock', 'mock-v1', issued);
  begin
    delete from private.app_secrets s where s.name = 'pronunciation_signing_secret';
    perform public.record_pronunciation_attempt('check', target_assignment, 0, 1, 'correct', 0.92, null, 'mock', 'mock-v1', sig, issued);
    raise exception 'Signed status was accepted without a configured secret';
  exception when object_not_in_prerequisite_state then
    if sqlerrm <> 'pronunciation_signing_not_configured' then raise; end if;
  end;

  -- No rejected call left an attempt behind
  if exists (select 1 from public.pronunciation_results r where r.session_id = target_assignment) then
    raise exception 'A rejected attempt was recorded';
  end if;

  -- Valid signed 'issue' for attempt 1 is accepted
  issued := pg_temp.now_ms();
  sig := pg_temp.sign_attempt(bob, 'check', target_assignment, 0, 1, 1, 'issue', 0.40, 'stress_misplaced', 'mock', 'mock-v1', issued);
  res := public.record_pronunciation_attempt('check', target_assignment, 0, 1, 'issue', 0.40, 'stress_misplaced', 'mock', 'mock-v1', sig, issued);
  if res->>'finalized' <> 'false' or res->>'attempts_used' <> '1' then
    raise exception 'Valid signed issue should be recorded as attempt 1: %', res;
  end if;

  -- Replaying the same signed result: the server-expected attempt is now 2
  begin
    perform public.record_pronunciation_attempt('check', target_assignment, 0, 1, 'issue', 0.40, 'stress_misplaced', 'mock', 'mock-v1', sig, issued);
    raise exception 'Replayed signature was accepted';
  exception when insufficient_privilege then
    if sqlerrm <> 'pronunciation_signature_invalid' then raise; end if;
  end;

  -- An 'issue' signed for attempt 1 cannot be turned into 'correct' for attempt 2 either
  sig := pg_temp.sign_attempt(bob, 'check', target_assignment, 0, 1, 1, 'correct', 0.92, null, 'mock', 'mock-v1', issued);
  begin
    perform public.record_pronunciation_attempt('check', target_assignment, 0, 1, 'correct', 0.92, null, 'mock', 'mock-v1', sig, issued);
    raise exception 'Signature for an earlier attempt was accepted';
  exception when insufficient_privilege then
    if sqlerrm <> 'pronunciation_signature_invalid' then raise; end if;
  end;

  -- Valid signed 'correct' for attempt 2 is accepted and finalizes
  issued := pg_temp.now_ms();
  sig := pg_temp.sign_attempt(bob, 'check', target_assignment, 0, 1, 2, 'correct', 0.92, null, 'mock', 'mock-v1', issued);
  res := public.record_pronunciation_attempt('check', target_assignment, 0, 1, 'correct', 0.92, null, 'mock', 'mock-v1', upper(sig), issued);
  if res->>'finalized' <> 'true' or res->>'final_status' <> 'correct' or res->>'attempts_used' <> '2' then
    raise exception 'Valid signed correct should finalize on attempt 2: %', res;
  end if;
  select q.pronunciation_status into q_status
    from public.assignment_check_questions q where q.assignment_id = target_assignment and q.question = 1;
  if q_status is distinct from 'correct' then raise exception 'Q1 should be correct, got %', q_status; end if;

  -- A tampered signature on 'unavailable' is still checked
  update public.assignment_checks set current_question = 2 where assignment_id = target_assignment;
  begin
    perform public.record_pronunciation_attempt('check', target_assignment, 0, 2, 'unavailable', null, 'mic_denied', 'client', 'none', repeat('0', 64), pg_temp.now_ms());
    raise exception 'Unavailable with a wrong signature was accepted';
  exception when insufficient_privilege then
    if sqlerrm <> 'pronunciation_signature_invalid' then raise; end if;
  end;

  -- Unsigned 'unavailable' (mic denied, unsupported browser) stays allowed, also without a secret
  -- (ZZ001 only undoes the delete and this attempt once they were checked)
  begin
    delete from private.app_secrets s where s.name = 'pronunciation_signing_secret';
    res := public.record_pronunciation_attempt('check', target_assignment, 0, 2, 'unavailable', null, 'mic_denied', 'client', 'none');
    if res->>'finalized' <> 'true' or res->>'final_status' <> 'unavailable' then
      raise exception 'Unsigned unavailable should finalize as unavailable without a secret: %', res;
    end if;
    raise sqlstate 'ZZ001';
  exception when sqlstate 'ZZ001' then null;
  end;
  res := public.record_pronunciation_attempt('check', target_assignment, 0, 2, 'unavailable', null, 'mic_denied', 'client', 'none');
  if res->>'finalized' <> 'true' or res->>'final_status' <> 'unavailable' then
    raise exception 'Unsigned unavailable should finalize as unavailable: %', res;
  end if;

  -- The secret and the signing helper are not reachable by API roles
  if has_table_privilege('authenticated', 'private.app_secrets', 'select')
    or has_table_privilege('anon', 'private.app_secrets', 'select') then
    raise exception 'API roles can read private.app_secrets';
  end if;
  if has_function_privilege('authenticated',
      'private.pronunciation_attempt_signature(uuid,text,uuid,integer,integer,integer,text,numeric,text,text,text,bigint)', 'execute')
    or has_function_privilege('anon',
      'private.pronunciation_attempt_signature(uuid,text,uuid,integer,integer,integer,text,numeric,text,text,text,bigint)', 'execute') then
    raise exception 'API roles can compute pronunciation signatures';
  end if;
  if to_regprocedure('public.record_pronunciation_attempt(text,uuid,integer,integer,text,numeric,text,text,text)') is not null then
    raise exception 'The unsigned 9-argument record_pronunciation_attempt still exists';
  end if;
end $$;

do $$
declare
  alice uuid := '00000000-0000-4000-8000-000000000001';
  bob uuid := '00000000-0000-4000-8000-000000000002';
  admin_id uuid := '00000000-0000-4000-8000-000000000005';
  alice_session uuid := gen_random_uuid();
  bob_session uuid := gen_random_uuid();
  group_id uuid := gen_random_uuid();
  target_assignment uuid := gen_random_uuid();
  today date := (now() at time zone 'Asia/Tashkent')::date;
  batch uuid;
  sense1 uuid;
  sense2 uuid;
  sense3 uuid;
  v1 uuid;
  v2 uuid;
  v3 uuid;
  res jsonb;
  q_status text;
  q_verdict text;
  ctx jsonb;
begin
  insert into auth.sessions(id, user_id) values (alice_session, alice), (bob_session, bob);
  insert into public.groups(id, name, level, starts_on) values (group_id, 'Pronunciation group', 'Fixture', today - 1);
  insert into public.enrollments(group_id, student_id, enrolled_on) values (group_id, bob, today - 1);
  insert into public.assignments(id, student_id, group_id, assigned_on, study_day, deadline_at)
    values (target_assignment, bob, group_id, today, 1, (today + 1)::timestamp at time zone 'Asia/Tashkent');

  insert into public.vocabulary_imports(owner_id, file_hash, rows, committed_at)
    values (admin_id, md5(group_id::text) || md5(group_id::text), '[]', now()) returning id into batch;

  insert into public.word_senses(word_key, sense_key) values (group_id || '-1', 'fixture') returning id into sense1;
  insert into public.word_senses(word_key, sense_key) values (group_id || '-2', 'fixture') returning id into sense2;
  insert into public.word_senses(word_key, sense_key) values (group_id || '-3', 'fixture') returning id into sense3;

  insert into public.word_versions(sense_id, version, import_id, content) values
    (sense1, 1, batch, jsonb_build_object('word', 'apple', 'translation', 'Яблоко', 'audio', 'https://example.test/apple.mp3', 'unit', 'Unit 1', 'level', 'Fixture', 'day', 1))
    returning id into v1;
  insert into public.word_versions(sense_id, version, import_id, content) values
    (sense2, 1, batch, jsonb_build_object('word', 'banana', 'translation', 'Банан', 'audio', 'https://example.test/banana.mp3', 'unit', 'Unit 1', 'level', 'Fixture', 'day', 1))
    returning id into v2;
  insert into public.word_versions(sense_id, version, import_id, content) values
    (sense3, 1, batch, jsonb_build_object('word', 'cherry', 'translation', 'Вишня', 'unit', 'Unit 1', 'level', 'Fixture', 'day', 1))
    returning id into v3;

  insert into public.assignment_items(assignment_id, position, word_version_id) values
    (target_assignment, 1, v1),
    (target_assignment, 2, v2),
    (target_assignment, 3, v3);

  insert into public.assignment_checks(assignment_id, current_question) values (target_assignment, 1);
  insert into public.assignment_check_questions(
    assignment_id, question, item_position, raw_answer, normalized_answer, verdict, answered_at
  ) values
    (target_assignment, 1, 1, 'apple', 'apple', 'correct', now()),
    (target_assignment, 2, 2, 'banana', 'banana', 'correct', now()),
    (target_assignment, 3, 3, 'cherry', 'cherry', 'correct', now());

  -- Foreign student cannot inspect context or record attempts
  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', alice, 'session_id', alice_session, 'role', 'authenticated')::text, true);
  begin
    perform public.pronunciation_question_context('check', target_assignment, 0, 1);
    raise exception 'Foreign student accessed pronunciation context';
  exception when insufficient_privilege then null;
  end;

  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', bob, 'session_id', bob_session, 'role', 'authenticated')::text, true);

  -- SPEC §5/§12: no spelling and no reference audio before the first oral attempt; counters start at zero
  -- (the server gets the word only from pronunciation_expected_word, see tests/spec12-answer-keys.sql)
  ctx := public.pronunciation_question_context('check', target_assignment, 0, 1);
  if ctx ? 'word' or ctx->>'audio' is not null
    or ctx->>'attempts_used' is distinct from '0' or ctx->>'max_attempts' is distinct from '4'
    or ctx->>'issue_recorded' is distinct from 'false' then
    raise exception 'Context before the first attempt must not reveal audio: %', ctx;
  end if;

  -- SPEC §8: after a failed attempt the context restores counter, issue state and reference audio (page reload)
  res := pg_temp.record_signed('check', target_assignment, 0, 1, 'issue', 0.42, 'pronunciation_issue', 'mock', 'mock-v1');
  ctx := public.pronunciation_question_context('check', target_assignment, 0, 1);
  if ctx->>'attempts_used' is distinct from '1' or ctx->>'max_attempts' is distinct from '4'
    or ctx->>'issue_recorded' is distinct from 'true'
    or ctx->>'audio' is distinct from 'https://example.test/apple.mp3' then
    raise exception 'Context after one issue attempt should restore the step: %', ctx;
  end if;

  -- Question 1: 3 issue attempts stay unfinalized and return reference audio; 4th finalizes as issue without changing written verdict
  if res->>'finalized' <> 'false' or res->>'reference_audio' <> 'https://example.test/apple.mp3' then
    raise exception 'Attempt 1 should not finalize: %', res;
  end if;
  for i in 2..3 loop
    res := pg_temp.record_signed('check', target_assignment, 0, 1, 'issue', 0.42, 'pronunciation_issue', 'mock', 'mock-v1');
    if res->>'finalized' <> 'false' or res->>'reference_audio' <> 'https://example.test/apple.mp3' then
      raise exception 'Attempt % should not finalize: %', i, res;
    end if;
  end loop;

  res := pg_temp.record_signed('check', target_assignment, 0, 1, 'issue', 0.40, 'pronunciation_issue', 'mock', 'mock-v1');
  if res->>'finalized' <> 'true' or res->>'final_status' <> 'issue' or res->>'attempts_used' <> '4' then
    raise exception '4th attempt should finalize as issue: %', res;
  end if;

  select pronunciation_status, verdict into q_status, q_verdict
  from public.assignment_check_questions where assignment_id = target_assignment and question = 1;
  if q_status <> 'issue' or q_verdict <> 'correct' then
    raise exception 'Written verdict was altered or status wrong: %, %', q_status, q_verdict;
  end if;

  -- Advance to question 2: issue then correct finalizes on attempt 2
  update public.assignment_checks set current_question = 2 where assignment_id = target_assignment;
  res := pg_temp.record_signed('check', target_assignment, 0, 2, 'issue', 0.45, 'pronunciation_issue', 'mock', 'mock-v1');
  if res->>'finalized' <> 'false' then
    raise exception 'First issue attempt on Q2 should not finalize: %', res;
  end if;
  res := pg_temp.record_signed('check', target_assignment, 0, 2, 'correct', 0.92, null, 'mock', 'mock-v1');
  if res->>'finalized' <> 'true' or res->>'final_status' <> 'correct' or res->>'attempts_used' <> '2' then
    raise exception 'Correct on attempt 2 should finalize: %', res;
  end if;

  -- Advance to question 3: unavailable finalizes immediately
  update public.assignment_checks set current_question = 3 where assignment_id = target_assignment;
  ctx := public.pronunciation_question_context('check', target_assignment, 0, 3);
  if ctx->>'audio' is not null or ctx->>'attempts_used' is distinct from '0'
    or ctx->>'issue_recorded' is distinct from 'false' then
    raise exception 'Fresh Q3 context should start clean: %', ctx;
  end if;
  res := public.record_pronunciation_attempt('check', target_assignment, 0, 3, 'unavailable', null, 'mic_denied', 'client', 'none');
  if res->>'finalized' <> 'true' or res->>'final_status' <> 'unavailable' then
    raise exception 'Unavailable should finalize immediately: %', res;
  end if;
end $$;
-- SPEC §6: once an attempt recorded 'issue', a later 'unavailable' (fallback button or
-- unavailable_reason) must keep the final status 'issue' so the teacher and scheduler see it.
do $$
declare
  bob uuid := '00000000-0000-4000-8000-000000000002';
  admin_id uuid := '00000000-0000-4000-8000-000000000005';
  bob_session uuid := gen_random_uuid();
  group_id uuid := gen_random_uuid();
  target_assignment uuid := gen_random_uuid();
  review uuid := gen_random_uuid();
  today date := (now() at time zone 'Asia/Tashkent')::date;
  batch uuid;
  sense uuid;
  version_id uuid;
  versions uuid[] := '{}';
  res jsonb;
  q_status text;
  q_reason text;
  h_status text;
begin
  insert into auth.sessions(id, user_id) values (bob_session, bob);
  insert into public.groups(id, name, level, starts_on) values (group_id, 'Pronunciation issue group', 'Fixture', today - 1);
  insert into public.enrollments(group_id, student_id, enrolled_on) values (group_id, bob, today - 1);
  insert into public.assignments(id, student_id, group_id, assigned_on, study_day, deadline_at)
    values (target_assignment, bob, group_id, today, 1, (today + 1)::timestamp at time zone 'Asia/Tashkent');
  insert into public.vocabulary_imports(owner_id, file_hash, rows, committed_at)
    values (admin_id, md5(group_id::text) || md5(group_id::text), '[]', now()) returning id into batch;
  for i in 1..3 loop
    insert into public.word_senses(word_key, sense_key) values (group_id || '-' || i, 'fixture') returning id into sense;
    insert into public.word_versions(sense_id, version, import_id, content) values
      (sense, 1, batch, jsonb_build_object('word', 'word' || i, 'translation', 'Слово ' || i,
        'audio', 'https://example.test/word' || i || '.mp3', 'unit', 'Unit 1', 'level', 'Fixture', 'day', 1))
      returning id into version_id;
    versions := versions || version_id;
    insert into public.assignment_items(assignment_id, position, word_version_id) values (target_assignment, i, versions[i]);
  end loop;

  insert into public.assignment_checks(assignment_id, current_question) values (target_assignment, 1);
  insert into public.assignment_check_questions(
    assignment_id, question, item_position, raw_answer, normalized_answer, verdict, answered_at
  ) select target_assignment, i, i, 'word' || i, 'word' || i, 'correct', now() from generate_series(1, 3) i;

  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', bob, 'session_id', bob_session, 'role', 'authenticated')::text, true);

  -- Check Q1: issue attempt, then the fallback button keeps 'issue' and the issue reason
  res := pg_temp.record_signed('check', target_assignment, 0, 1, 'issue', 0.41, 'stress_misplaced', 'mock', 'mock-v1');
  if res->>'finalized' <> 'false' then raise exception 'Check Q1 issue attempt should not finalize: %', res; end if;
  perform public.advance_assignment_check(target_assignment, 1, 'unavailable');
  select q.pronunciation_status, q.pronunciation_reason into q_status, q_reason
    from public.assignment_check_questions q where q.assignment_id = target_assignment and q.question = 1;
  if q_status is distinct from 'issue' or q_reason is distinct from 'stress_misplaced' then
    raise exception 'Check Q1 fallback after issue should stay issue/stress_misplaced, got %/%', q_status, q_reason;
  end if;
  select h.pronunciation_status into h_status from public.review_history h
    where h.student_id = bob and h.source_kind = 'initial' and h.source_key = target_assignment::text || ':1';
  if h_status is distinct from 'issue' then raise exception 'Check Q1 scheduler should receive issue, got %', h_status; end if;
  perform public.advance_assignment_check(target_assignment, 1, 'next');
  if (select c.current_question from public.assignment_checks c where c.assignment_id = target_assignment) <> 2 then
    raise exception 'Check flow did not move on after issue fallback';
  end if;

  -- Check Q2: issue attempt, then unavailable_reason (mic denied) finalizes as issue
  perform pg_temp.record_signed('check', target_assignment, 0, 2, 'issue', 0.38, null, 'mock', 'mock-v1');
  res := public.record_pronunciation_attempt('check', target_assignment, 0, 2, 'unavailable', null, 'mic_denied', 'client', 'none');
  if res->>'finalized' <> 'true' or res->>'final_status' <> 'issue' then
    raise exception 'Check Q2 unavailable after issue should finalize as issue: %', res;
  end if;
  select q.pronunciation_status, q.pronunciation_reason into q_status, q_reason
    from public.assignment_check_questions q where q.assignment_id = target_assignment and q.question = 2;
  if q_status is distinct from 'issue' or q_reason is distinct from 'pronunciation_issue' then
    raise exception 'Check Q2 should be issue/pronunciation_issue, got %/%', q_status, q_reason;
  end if;
  perform public.advance_assignment_check(target_assignment, 2, 'next');

  -- Check Q3: no prior attempt, the fallback button still records unavailable
  perform public.advance_assignment_check(target_assignment, 3, 'unavailable');
  select q.pronunciation_status, q.pronunciation_reason into q_status, q_reason
    from public.assignment_check_questions q where q.assignment_id = target_assignment and q.question = 3;
  if q_status is distinct from 'unavailable' or q_reason is distinct from 'provider_not_configured' then
    raise exception 'Check Q3 without attempts should be unavailable/provider_not_configured, got %/%', q_status, q_reason;
  end if;

  -- Follow-up retake: same two paths
  update public.assignment_checks set finished_at = now() where assignment_id = target_assignment;
  insert into public.assignment_followup_rounds(assignment_id, round_number, phase, current_question)
    values (target_assignment, 1, 'retake', 1);
  insert into public.assignment_followup_questions(
    assignment_id, round_number, kind, question, item_position, raw_answer, normalized_answer, verdict, answered_at
  ) select target_assignment, 1, 'retake', i, i, 'word' || i, 'word' || i, 'correct', now() from generate_series(1, 2) i;

  perform pg_temp.record_signed('followup', target_assignment, 1, 1, 'issue', 0.40, 'vowel_length', 'mock', 'mock-v1');
  perform public.advance_assignment_followup(target_assignment, 1, 1, 'unavailable');
  select q.pronunciation_status, q.pronunciation_reason into q_status, q_reason
    from public.assignment_followup_questions q
    where q.assignment_id = target_assignment and q.round_number = 1 and q.kind = 'retake' and q.question = 1;
  if q_status is distinct from 'issue' or q_reason is distinct from 'vowel_length' then
    raise exception 'Retake Q1 fallback after issue should stay issue/vowel_length, got %/%', q_status, q_reason;
  end if;
  select h.pronunciation_status into h_status from public.review_history h
    where h.student_id = bob and h.source_kind = 'retake' and h.source_key = target_assignment::text || ':1:1';
  if h_status is distinct from 'issue' then raise exception 'Retake Q1 scheduler should receive issue, got %', h_status; end if;
  perform public.advance_assignment_followup(target_assignment, 1, 1, 'next');

  perform pg_temp.record_signed('followup', target_assignment, 1, 2, 'issue', 0.40, 'vowel_length', 'mock', 'mock-v1');
  res := public.record_pronunciation_attempt('followup', target_assignment, 1, 2, 'unavailable', null, 'provider_error', 'mock', 'mock-v1');
  if res->>'final_status' is distinct from 'issue' then
    raise exception 'Retake Q2 unavailable after issue should finalize as issue: %', res;
  end if;

  -- Review session: same two paths; the scheduler receives 'issue'
  insert into public.review_sessions(id, student_id, current_question) values (review, bob, 1);
  insert into public.review_session_questions(
    session_id, question, word_version_id, presented_at, raw_answer, normalized_answer, verdict, answered_at, response_ms
  ) select review, i, versions[i], now(), 'word' || i, 'word' || i, 'correct', now(), 1500 from generate_series(1, 3) i;

  perform pg_temp.record_signed('review', review, 0, 1, 'issue', 0.40, 'stress_misplaced', 'mock', 'mock-v1');
  perform public.advance_review_session(review, 1, 'unavailable');
  select q.pronunciation_status, q.pronunciation_reason into q_status, q_reason
    from public.review_session_questions q where q.session_id = review and q.question = 1;
  if q_status is distinct from 'issue' or q_reason is distinct from 'stress_misplaced' then
    raise exception 'Review Q1 fallback after issue should stay issue/stress_misplaced, got %/%', q_status, q_reason;
  end if;
  select h.pronunciation_status into h_status from public.review_history h
    where h.student_id = bob and h.source_kind = 'review' and h.source_key = review::text || '/1';
  if h_status is distinct from 'issue' then raise exception 'Review Q1 scheduler should receive issue, got %', h_status; end if;
  perform public.advance_review_session(review, 1, 'next');

  perform pg_temp.record_signed('review', review, 0, 2, 'issue', 0.40, null, 'mock', 'mock-v1');
  res := public.record_pronunciation_attempt('review', review, 0, 2, 'unavailable', null, 'service_down', 'client', 'none');
  select h.pronunciation_status into h_status from public.review_history h
    where h.student_id = bob and h.source_kind = 'review' and h.source_key = review::text || '/2';
  if res->>'final_status' is distinct from 'issue' or h_status is distinct from 'issue'
    or (select q.pronunciation_status from public.review_session_questions q
        where q.session_id = review and q.question = 2) is distinct from 'issue' then
    raise exception 'Review Q2 unavailable after issue should finalize as issue: %, history %', res, h_status;
  end if;
  perform public.advance_review_session(review, 2, 'next');

  -- Review Q3: an unsure recognition or a silent recording allows all four tries and never becomes the student's issue.
  for i in 1..4 loop
    res := public.record_pronunciation_attempt('review', review, 0, 3, 'unavailable', null,
      case when i % 2 = 0 then 'low_confidence' else 'no_speech' end, 'vosk', 'test');
    if (res->>'finalized')::boolean is distinct from (i = 4) or (res->>'attempts_used')::integer <> i then
      raise exception 'Unsure attempt % has an unexpected result: %', i, res;
    end if;
  end loop;
  select h.pronunciation_status into h_status from public.review_history h
    where h.student_id = bob and h.source_kind = 'review' and h.source_key = review::text || '/3';
  if res->>'final_status' is distinct from 'unavailable' or h_status is distinct from 'unavailable' then
    raise exception 'Review Q3 should finalize as unavailable: %, history %', res, h_status;
  end if;
end $$;

-- Open audit fix 3: idempotent attempt_key does not spend a second attempt on retry.
do $$
declare
  bob uuid := '00000000-0000-4000-8000-000000000002';
  admin_id uuid := '00000000-0000-4000-8000-000000000005';
  bob_session uuid := gen_random_uuid();
  group_id uuid := gen_random_uuid();
  target_assignment uuid := gen_random_uuid();
  today date := (now() at time zone 'Asia/Tashkent')::date;
  batch uuid;
  sense uuid;
  version_id uuid;
  key1 uuid := gen_random_uuid();
  key2 uuid := gen_random_uuid();
  issued bigint;
  sig text;
  res1 jsonb;
  res2 jsonb;
  res3 jsonb;
  res4 jsonb;
  row_count integer;
begin
  insert into auth.sessions(id, user_id) values (bob_session, bob);
  insert into public.groups(id, name, level, starts_on) values (group_id, 'Pron idempotency', 'Fixture', today - 1);
  insert into public.enrollments(group_id, student_id, enrolled_on) values (group_id, bob, today - 1);
  insert into public.vocabulary_imports(owner_id, file_hash, rows, committed_at)
    values (admin_id, md5(group_id::text) || md5(group_id::text), '[]', now()) returning id into batch;
  insert into public.word_senses(word_key, sense_key) values (group_id || '-1', 'fixture') returning id into sense;
  insert into public.word_versions(sense_id, version, import_id, content)
    values (sense, 1, batch, jsonb_build_object(
      'word', 'echo', 'translation', 'Эхо', 'unit', 'U1', 'level', 'Fixture', 'day', 1,
      'audio', 'https://example.test/echo.mp3'
    )) returning id into version_id;

  insert into public.assignments(id, student_id, group_id, assigned_on, study_day, deadline_at)
    values (target_assignment, bob, group_id, today, 1, now() + interval '1 day');
  insert into public.assignment_items(assignment_id, position, word_version_id)
    values (target_assignment, 1, version_id);
  insert into public.assignment_checks(assignment_id, current_question) values (target_assignment, 1);
  insert into public.assignment_check_questions(
    assignment_id, question, item_position, raw_answer, normalized_answer, verdict, answered_at
  ) values (target_assignment, 1, 1, 'echo', 'echo', 'correct', now());

  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', bob, 'session_id', bob_session, 'role', 'authenticated')::text, true);

  issued := pg_temp.now_ms();
  sig := pg_temp.sign_attempt(bob, 'check', target_assignment, 0, 1, 1, 'issue', 0.40, 'stress', 'mock', 'mock-v1', issued);
  res1 := public.record_pronunciation_attempt('check', target_assignment, 0, 1, 'issue', 0.40, 'stress', 'mock', 'mock-v1', sig, issued, key1);
  if (res1->>'attempts_used')::integer <> 1 or (res1->>'finalized')::boolean then
    raise exception 'Unexpected first attempt response: %', res1;
  end if;

  -- Replay with the same attempt_key (even without a fresh signature for attempt 2): must not add a row.
  res2 := public.record_pronunciation_attempt('check', target_assignment, 0, 1, 'issue', 0.40, 'stress', 'mock', 'mock-v1', sig, issued, key1);
  select count(*) into row_count from public.pronunciation_results r
    where r.student_id = bob and r.session_id = target_assignment and r.question = 1;
  if row_count <> 1 or (res2->>'attempts_used')::integer <> 1 or coalesce((res2->>'replayed')::boolean, false) is not true then
    raise exception 'Replay spent an attempt or missed replayed flag: rows=%, res=%', row_count, res2;
  end if;

  -- A different attempt_key records attempt 2 (and finalizes on 'correct').
  issued := pg_temp.now_ms();
  sig := pg_temp.sign_attempt(bob, 'check', target_assignment, 0, 1, 2, 'correct', 0.95, null, 'mock', 'mock-v1', issued);
  res3 := public.record_pronunciation_attempt('check', target_assignment, 0, 1, 'correct', 0.95, null, 'mock', 'mock-v1', sig, issued, key2);
  if (res3->>'attempts_used')::integer <> 2 or (res3->>'finalized')::boolean is not true then
    raise exception 'Second key did not record attempt 2: %', res3;
  end if;

  -- Replaying key2 after finalization still returns finalized + replayed without error.
  res4 := public.record_pronunciation_attempt('check', target_assignment, 0, 1, 'correct', 0.95, null, 'mock', 'mock-v1', sig, issued, key2);
  if (res4->>'attempts_used')::integer <> 2 or (res4->>'finalized')::boolean is not true
    or res4->>'final_status' is distinct from 'correct' or coalesce((res4->>'replayed')::boolean, false) is not true then
    raise exception 'Replay after finalization failed: %', res4;
  end if;
end $$;
rollback;
