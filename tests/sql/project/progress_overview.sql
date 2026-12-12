-- Student progress overview: each student sees only their own counts, and a caller
-- without a live student session (anonymous) is rejected.
begin;
do $$
declare
  alice uuid := '00000000-0000-4000-8000-000000000001';
  bob uuid := '00000000-0000-4000-8000-000000000002';
  admin_id uuid := '00000000-0000-4000-8000-000000000005';
  alice_session uuid := gen_random_uuid();
  bob_session uuid := gen_random_uuid();
  batch uuid := gen_random_uuid();
  a_sense1 uuid := gen_random_uuid();
  a_sense2 uuid := gen_random_uuid();
  b_sense uuid := gen_random_uuid();
  a_ver1 uuid := gen_random_uuid();
  a_ver2 uuid := gen_random_uuid();
  b_ver uuid := gen_random_uuid();
  today date := (now() at time zone 'Asia/Tashkent')::date;
  result jsonb;
  stage0 jsonb;
  stage3 jsonb;
begin
  insert into auth.sessions(id, user_id) values
    (alice_session, alice), (bob_session, bob);

  insert into public.vocabulary_imports(id, owner_id, file_hash, rows, committed_at)
    values (batch, admin_id, md5(batch::text) || md5(batch::text), '[]', now());

  insert into public.word_senses(id, word_key, sense_key) values
    (a_sense1, a_sense1::text, 'primary'),
    (a_sense2, a_sense2::text, 'primary'),
    (b_sense, b_sense::text, 'primary');
  insert into public.word_versions(id, sense_id, version, import_id, content) values
    (a_ver1, a_sense1, 1, batch, jsonb_build_object('word', 'apple', 'translation', 'Яблоко', 'level', 'Beginner', 'day', 1)),
    (a_ver2, a_sense2, 1, batch, jsonb_build_object('word', 'banana', 'translation', 'Банан', 'level', 'Beginner', 'day', 1)),
    (b_ver, b_sense, 1, batch, jsonb_build_object('word', 'cherry', 'translation', 'Вишня', 'level', 'Beginner', 'day', 1));

  -- Alice: one word at stage 0 due in two days, one mastered word.
  insert into public.learner_word_state(student_id, sense_id, word_version_id, stage, next_due_at, next_interval, weak, last_checked_at)
    values (alice, a_sense1, a_ver1, 0, (today + 2)::timestamp at time zone 'Asia/Tashkent', '2h', false, now() - interval '1 day');
  insert into public.learner_word_state(student_id, sense_id, word_version_id, stage, next_due_at, next_interval, weak, last_checked_at, mastered_at)
    values (alice, a_sense2, a_ver2, 4, null, null, false, now() - interval '30 days', now() - interval '1 day');

  -- Bob: one word at stage 3 due in four days.
  insert into public.learner_word_state(student_id, sense_id, word_version_id, stage, next_due_at, next_interval, weak, last_checked_at)
    values (bob, b_sense, b_ver, 3, (today + 4)::timestamp at time zone 'Asia/Tashkent', '30d', false, now() - interval '1 day');

  -- Alice answered today and yesterday (streak 2); Bob only today (streak 1).
  insert into public.review_history(student_id, sense_id, word_version_id, source_kind, source_key, checked_at, verdict, stage_before, stage_after)
    values
      (alice, a_sense1, a_ver1, 'review', 'a-1', today::timestamp at time zone 'Asia/Tashkent', 'correct', 0, 0),
      (alice, a_sense1, a_ver1, 'review', 'a-2', (today - 1)::timestamp at time zone 'Asia/Tashkent', 'correct', 0, 0),
      (bob, b_sense, b_ver, 'review', 'b-1', today::timestamp at time zone 'Asia/Tashkent', 'correct', 0, 0);

  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', alice, 'session_id', alice_session, 'role', 'authenticated')::text, true);

  result := public.my_progress_overview();

  stage0 := result #> '{stages,0}';
  if stage0->>'stage' is distinct from '0'
     or stage0->>'label' is distinct from '2 ч'
     or stage0->>'count' is distinct from '1' then
    raise exception 'Unexpected Alice stage 0: %', stage0;
  end if;
  stage3 := result #> '{stages,3}';
  if stage3->>'count' is distinct from '0' then
    raise exception 'Alice must not see Bob''s stage-3 word: %', stage3;
  end if;
  if result->>'mastered' is distinct from '1' then
    raise exception 'Unexpected Alice mastered count: %', result->>'mastered';
  end if;
  if result #>> '{forecast,2,day}' is distinct from (today + 2)::text
     or result #>> '{forecast,2,count}' is distinct from '1' then
    raise exception 'Unexpected Alice forecast: %', result->'forecast';
  end if;
  if result #>> '{activity,83,count}' is distinct from '1' then
    raise exception 'Unexpected Alice activity today: %', result->'activity';
  end if;
  if result->>'streak' is distinct from '2' then
    raise exception 'Unexpected Alice streak: %', result->>'streak';
  end if;

  -- Bob sees only his own word (stage 3), no mastered words, a one-day streak.
  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', bob, 'session_id', bob_session, 'role', 'authenticated')::text, true);
  result := public.my_progress_overview();
  stage0 := result #> '{stages,0}';
  stage3 := result #> '{stages,3}';
  if stage0->>'count' is distinct from '0'
     or stage3->>'count' is distinct from '1'
     or result->>'mastered' is distinct from '0'
     or result->>'streak' is distinct from '1' then
    raise exception 'Unexpected Bob overview: %', result;
  end if;

  -- Anonymous (no live session) is rejected.
  perform set_config('request.jwt.claims', '', true);
  begin
    perform public.my_progress_overview();
    raise exception 'Anonymous caller read progress';
  exception when insufficient_privilege then null;
  end;
end $$;
rollback;
