begin;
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

  ctx := public.pronunciation_question_context('check', target_assignment, 0, 1);
  if ctx->>'word' <> 'apple' or ctx->>'audio' <> 'https://example.test/apple.mp3' then
    raise exception 'Unexpected pronunciation context: %', ctx;
  end if;

  -- Question 1: 3 issue attempts stay unfinalized and return reference audio; 4th finalizes as issue without changing written verdict
  for i in 1..3 loop
    res := public.record_pronunciation_attempt('check', target_assignment, 0, 1, 'issue', 0.42, 'pronunciation_issue', 'mock', 'mock-v1');
    if res->>'finalized' <> 'false' or res->>'reference_audio' <> 'https://example.test/apple.mp3' then
      raise exception 'Attempt % should not finalize: %', i, res;
    end if;
  end loop;

  res := public.record_pronunciation_attempt('check', target_assignment, 0, 1, 'issue', 0.40, 'pronunciation_issue', 'mock', 'mock-v1');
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
  res := public.record_pronunciation_attempt('check', target_assignment, 0, 2, 'issue', 0.45, 'pronunciation_issue', 'mock', 'mock-v1');
  if res->>'finalized' <> 'false' then
    raise exception 'First issue attempt on Q2 should not finalize: %', res;
  end if;
  res := public.record_pronunciation_attempt('check', target_assignment, 0, 2, 'correct', 0.92, null, 'mock', 'mock-v1');
  if res->>'finalized' <> 'true' or res->>'final_status' <> 'correct' or res->>'attempts_used' <> '2' then
    raise exception 'Correct on attempt 2 should finalize: %', res;
  end if;

  -- Advance to question 3: unavailable finalizes immediately
  update public.assignment_checks set current_question = 3 where assignment_id = target_assignment;
  res := public.record_pronunciation_attempt('check', target_assignment, 0, 3, 'unavailable', null, 'mic_denied', 'client', 'none');
  if res->>'finalized' <> 'true' or res->>'final_status' <> 'unavailable' then
    raise exception 'Unavailable should finalize immediately: %', res;
  end if;
end $$;
rollback;
