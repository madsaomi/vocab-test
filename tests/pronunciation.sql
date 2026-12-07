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
  res := public.record_pronunciation_attempt('check', target_assignment, 0, 1, 'issue', 0.41, 'stress_misplaced', 'mock', 'mock-v1');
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
  perform public.record_pronunciation_attempt('check', target_assignment, 0, 2, 'issue', 0.38, null, 'mock', 'mock-v1');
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

  perform public.record_pronunciation_attempt('followup', target_assignment, 1, 1, 'issue', 0.40, 'vowel_length', 'mock', 'mock-v1');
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

  perform public.record_pronunciation_attempt('followup', target_assignment, 1, 2, 'issue', 0.40, 'vowel_length', 'mock', 'mock-v1');
  res := public.record_pronunciation_attempt('followup', target_assignment, 1, 2, 'unavailable', 0.20, 'low_confidence', 'mock', 'mock-v1');
  if res->>'final_status' is distinct from 'issue' then
    raise exception 'Retake Q2 unavailable after issue should finalize as issue: %', res;
  end if;

  -- Review session: same two paths; the scheduler receives 'issue'
  insert into public.review_sessions(id, student_id, current_question) values (review, bob, 1);
  insert into public.review_session_questions(
    session_id, question, word_version_id, presented_at, raw_answer, normalized_answer, verdict, answered_at, response_ms
  ) select review, i, versions[i], now(), 'word' || i, 'word' || i, 'correct', now(), 1500 from generate_series(1, 2) i;

  perform public.record_pronunciation_attempt('review', review, 0, 1, 'issue', 0.40, 'stress_misplaced', 'mock', 'mock-v1');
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

  perform public.record_pronunciation_attempt('review', review, 0, 2, 'issue', 0.40, null, 'mock', 'mock-v1');
  res := public.record_pronunciation_attempt('review', review, 0, 2, 'unavailable', null, 'service_down', 'client', 'none');
  select h.pronunciation_status into h_status from public.review_history h
    where h.student_id = bob and h.source_kind = 'review' and h.source_key = review::text || '/2';
  if res->>'final_status' is distinct from 'issue' or h_status is distinct from 'issue'
    or (select q.pronunciation_status from public.review_session_questions q
        where q.session_id = review and q.question = 2) is distinct from 'issue' then
    raise exception 'Review Q2 unavailable after issue should finalize as issue: %, history %', res, h_status;
  end if;
end $$;
rollback;
