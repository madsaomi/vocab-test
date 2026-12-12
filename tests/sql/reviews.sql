-- This transaction uses new learners and words so their review queues are isolated.
begin;

create function pg_temp.expect_schedule(learner uuid, sense uuid, expected_stage integer,
  expected_interval text, expected_due timestamptz, expected_weak boolean) returns void
language plpgsql as $$
declare state public.learner_word_state%rowtype;
begin
  select * into state from public.learner_word_state w
    where w.student_id = learner and w.sense_id = sense;
  if not found or state.stage is distinct from expected_stage
    or state.next_interval is distinct from expected_interval
    or state.next_due_at is distinct from expected_due or state.weak is distinct from expected_weak then
    raise exception 'Unexpected schedule. Expected stage %, interval %, due %, weak %. State: %',
      expected_stage, expected_interval, expected_due, expected_weak, to_jsonb(state);
  end if;
end
$$;

do $$
declare
  alice uuid := gen_random_uuid();
  bob uuid := gen_random_uuid();
  carol uuid := gen_random_uuid();
  successes integer;
  admin_id uuid := '00000000-0000-4000-8000-000000000005';
  batch uuid := gen_random_uuid();
  senses uuid[] := array[gen_random_uuid(), gen_random_uuid(), gen_random_uuid()];
  versions uuid[] := array[gen_random_uuid(), gen_random_uuid(), gen_random_uuid()];
  levels text[] := array['B1', 'B2', 'A1'];
  words text[] := array['bench', 'meadow', 'shelf'];
  intervals interval[] := array['2 hours', '2 days', '7 days', '30 days']::interval[];
  interval_keys text[] := array['2h', '2d', '7d', '30d'];
  checked timestamptz := now() - interval '150 days';
  current_due timestamptz;
  event_count bigint;
  alice_session uuid := gen_random_uuid();
  bob_session uuid := gen_random_uuid();
  active_review uuid;
  next_review uuid;
  feedback_at timestamptz;
  result jsonb;
begin
  update public.review_settings set session_limit = 1, short_minutes = 120,
    day_two = 2, day_week = 7, day_month = 30, day_extended = 60 where id;
  insert into auth.users(id, email) values (alice, alice || '@example.test'), (bob, bob || '@example.test');
  insert into public.profiles(id, display_name) values (alice, 'Review test A'), (bob, 'Review test B');
  insert into public.user_roles values (alice, 'student'), (bob, 'student');
  insert into public.vocabulary_imports(id, owner_id, file_hash, rows, committed_at)
    values (batch, admin_id, md5(batch::text) || md5(batch::text), '[]', now());
  for i in 1..cardinality(versions) loop
    insert into public.word_senses(id, word_key, sense_key) values (senses[i], senses[i]::text, 'primary');
    insert into public.word_versions(id, sense_id, version, import_id, content)
      values (versions[i], senses[i], 1, batch, jsonb_build_object(
        'level', 'Beginner', 'cefr', levels[i], 'day', 1, 'word', words[i],
        'translation', 'Учебный стимул ' || i));
  end loop;

  for i in 1..2 loop
    perform private.apply_review_outcome(alice, versions[i], 'initial', 'initial-' || i,
      checked, 'correct', 'unavailable', 1200);
    current_due := checked + intervals[1];
    perform pg_temp.expect_schedule(alice, senses[i], 0, '2h', current_due, false);
    for checkpoint in 1..cardinality(intervals) loop
      perform private.apply_review_outcome(alice, versions[i], 'review', 'review-' || i || '-' || checkpoint,
        current_due, 'correct', 'unavailable', 1000);
      if checkpoint < cardinality(intervals) then
        current_due := current_due + intervals[checkpoint + 1];
        perform pg_temp.expect_schedule(alice, senses[i], checkpoint,
          interval_keys[checkpoint + 1], current_due, false);
      end if;
    end loop;
    if i = 1 then
      if not exists (select 1 from public.learner_word_state w
        where w.student_id = alice and w.sense_id = senses[i] and w.next_due_at is null and w.mastered_at = current_due) then
        raise exception 'A B1 word must master after its successful monthly review';
      end if;
    else
      perform pg_temp.expect_schedule(alice, senses[i], 4, '60d', current_due + interval '60 days', false);
      if exists (select 1 from public.learner_word_state w
        where w.student_id = alice and w.sense_id = senses[i] and w.mastered_at is not null) then
        raise exception 'A B2 word must remain in the review queue';
      end if;
      perform private.apply_review_outcome(alice, versions[i], 'review', 'review-2-sixty',
        current_due + interval '60 days', 'correct', 'unavailable', 900);
      perform pg_temp.expect_schedule(alice, senses[i], 4, '60d', current_due + interval '120 days', false);
    end if;
  end loop;

  perform private.apply_review_outcome(bob, versions[1], 'initial', 'bob-initial',
    checked + interval '20 minutes', 'incorrect', 'unavailable', 1500);
  perform pg_temp.expect_schedule(bob, senses[1], 0, '2h', checked + interval '140 minutes', true);
  if not exists (select 1 from public.learner_word_state w
    where w.student_id = alice and w.sense_id = senses[1] and w.mastered_at is not null) then
    raise exception 'A second learner changed another learner''s mastery';
  end if;

  perform private.apply_review_outcome(alice, versions[3], 'initial', 'lapse-start',
    checked, 'correct', 'unavailable', 700);
  perform private.apply_review_outcome(alice, versions[3], 'review', 'lapse-two-hours',
    checked + interval '2 hours', 'correct', 'unavailable', 700);
  perform private.apply_review_outcome(alice, versions[3], 'review', 'lapse-two-days',
    checked + interval '2 days 2 hours', 'correct', 'unavailable', 700);
  current_due := checked + interval '9 days 2 hours';
  perform pg_temp.expect_schedule(alice, senses[3], 2, '7d', current_due, false);

  perform private.apply_review_outcome(alice, versions[3], 'review', 'lapse-spelling',
    current_due, 'spelling', 'unavailable', 760);
  perform pg_temp.expect_schedule(alice, senses[3], 2, '2h', current_due + interval '2 hours', true);
  perform private.apply_review_outcome(alice, versions[3], 'review', 'lapse-remedy',
    current_due + interval '2 hours', 'correct', 'unavailable', 740);
  current_due := current_due + interval '7 days 2 hours';
  perform pg_temp.expect_schedule(alice, senses[3], 2, '7d', current_due, false);

  select count(*) into event_count from public.review_history h where h.student_id = alice and h.sense_id = senses[3];
  perform private.apply_review_outcome(alice, versions[3], 'review', 'lapse-wrong',
    current_due + interval '30 minutes', 'incorrect', 'unavailable', 850);
  perform private.apply_review_outcome(alice, versions[3], 'review', 'lapse-wrong',
    current_due + interval '31 minutes', 'correct', 'unavailable', 900);
  perform pg_temp.expect_schedule(alice, senses[3], 1, '2h', current_due + interval '150 minutes', true);
  if (select count(*) from public.review_history h where h.student_id = alice and h.sense_id = senses[3]) <> event_count + 1
    or not exists (select 1 from public.review_history h where h.student_id = alice
      and h.source_key = 'lapse-wrong' and h.verdict = 'incorrect' and h.response_ms = 850
      and h.interval_key = '7d' and h.due_before = current_due and h.due_after = current_due + interval '150 minutes') then
    raise exception 'A duplicate outcome changed the schedule or overwrote its history';
  end if;

  -- SPEC §5, §7 p.3: a retake answer comes after the correct answer was shown in the correction round.
  -- It is never an independent success, never advances the stage, and a corrected lapse returns
  -- a short interval after that correction rather than after the original wrong answer.
  insert into auth.users(id, email) values (carol, carol || '@example.test');
  insert into public.profiles(id, display_name) values (carol, 'Review test C');
  insert into public.user_roles values (carol, 'student');
  perform private.apply_review_outcome(carol, versions[2], 'initial', 'carol-known',
    checked, 'correct', 'unavailable', null);
  perform private.apply_review_outcome(carol, versions[2], 'review', 'carol-known-2h',
    checked + interval '2 hours', 'correct', 'unavailable', 600);
  perform private.apply_review_outcome(carol, versions[2], 'review', 'carol-known-2d',
    checked + interval '2 days 2 hours', 'correct', 'unavailable', 600);
  current_due := checked + interval '9 days 2 hours';
  perform pg_temp.expect_schedule(carol, senses[2], 2, '7d', current_due, false);
  select w.independent_successes into successes from public.learner_word_state w
    where w.student_id = carol and w.sense_id = senses[2];
  perform private.apply_review_outcome(carol, versions[2], 'initial', 'carol-reassigned',
    current_due, 'incorrect', 'unavailable', null);
  perform pg_temp.expect_schedule(carol, senses[2], 1, '2h', current_due + interval '2 hours', true);
  -- Owner decision (§7.3): an incorrect retake does not drop the stage a second time (stays at 1, +2h).
  perform private.apply_review_outcome(carol, versions[2], 'retake', 'carol-reassigned:1:0',
    current_due + interval '20 minutes', 'incorrect', 'unavailable', null);
  perform pg_temp.expect_schedule(carol, senses[2], 1, '2h', current_due + interval '140 minutes', true);
  perform private.apply_review_outcome(carol, versions[2], 'retake', 'carol-reassigned:1:1',
    current_due + interval '40 minutes', 'correct', 'unavailable', null);
  perform pg_temp.expect_schedule(carol, senses[2], 1, '2h', current_due + interval '160 minutes', true);
  if (select w.independent_successes from public.learner_word_state w
    where w.student_id = carol and w.sense_id = senses[2]) is distinct from successes then
    raise exception 'A corrected retake answer counted as an independent success';
  end if;
  perform private.apply_review_outcome(carol, versions[2], 'review', 'carol-remedy',
    current_due + interval '160 minutes', 'correct', 'unavailable', 600);
  perform pg_temp.expect_schedule(carol, senses[2], 1, '2d', current_due + interval '2 days 160 minutes', false);

  perform private.apply_review_outcome(carol, versions[3], 'initial', 'carol-new',
    checked, 'correct', 'unavailable', null);
  perform private.apply_review_outcome(carol, versions[3], 'retake', 'carol-new:1:2',
    checked + interval '30 minutes', 'correct', 'unavailable', null);
  perform private.apply_review_outcome(carol, versions[3], 'retake', 'carol-new:2:2',
    checked + interval '50 minutes', 'spelling', 'unavailable', null);
  perform pg_temp.expect_schedule(carol, senses[3], 0, '2h', checked + interval '170 minutes', true);
  if (select w.independent_successes from public.learner_word_state w
    where w.student_id = carol and w.sense_id = senses[3]) is distinct from 1 then
    raise exception 'Retake answers changed the count of independent successes';
  end if;

  -- Bob has one weak and one strong due word and a third word due in the future.
  perform private.apply_review_outcome(bob, versions[2], 'initial', 'bob-due',
    checked, 'correct', 'unavailable', 500);
  perform private.apply_review_outcome(bob, versions[3], 'initial', 'bob-future',
    now(), 'correct', 'unavailable', 500);
  insert into auth.sessions(id, user_id) values (alice_session, alice), (bob_session, bob);
  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', bob, 'session_id', bob_session, 'role', 'authenticated')::text, true);
  result := public.review_overview();
  if result ->> 'due_count' is distinct from '2' then raise exception 'Unexpected due queue: %', result; end if;
  active_review := public.start_review_session();
  if active_review is null or public.start_review_session() is distinct from active_review then
    raise exception 'A second review start created another active session';
  end if;
  result := public.read_review_session(active_review);
  if result ->> 'phase' is distinct from 'question' or result ->> 'total' is distinct from '1'
    or result ->> 'prompt' is distinct from 'Учебный стимул 1'
    or result ?| array['expected', 'audio', 'verdict'] then
    raise exception 'Review did not prioritize the weak word or leaked the answer: %', result;
  end if;

  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', alice, 'session_id', alice_session, 'role', 'authenticated')::text, true);
  begin
    perform public.read_review_session(active_review);
    raise exception 'A learner can read another learner''s review';
  exception when insufficient_privilege then null;
  end;
  begin
    perform public.advance_review_session(active_review, 1, 'write', words[1]);
    raise exception 'A learner can answer another learner''s review';
  exception when insufficient_privilege then null;
  end;
  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', bob, 'session_id', bob_session, 'role', 'authenticated')::text, true);

  perform public.advance_review_session(active_review, 1, 'write', 'unknown');
  perform public.advance_review_session(active_review, 1, 'write', words[1]);
  result := public.read_review_session(active_review);
  if result ->> 'phase' is distinct from 'pronunciation' or result ->> 'answer' is distinct from 'unknown'
    or result ?| array['expected', 'audio', 'verdict'] then
    raise exception 'Review changed the first answer or revealed its score too early: %', result;
  end if;
  perform public.advance_review_session(active_review, 1, 'unavailable');
  perform public.advance_review_session(active_review, 1, 'unavailable');
  result := public.read_review_session(active_review);
  if result ->> 'phase' is distinct from 'feedback' or result ->> 'verdict' is distinct from 'incorrect'
    or result ->> 'expected' is distinct from words[1] then
    raise exception 'Unexpected review feedback: %', result;
  end if;
  select q.pronunciation_recorded_at into feedback_at from public.review_session_questions q
    where q.session_id = active_review and q.question = 1;
  perform pg_temp.expect_schedule(bob, senses[1], 0, '2h', feedback_at + interval '2 hours', true);
  if feedback_at is null or (select count(*) from public.review_history h
    where h.student_id = bob and h.source_kind = 'review' and h.sense_id = senses[1]
      and h.checked_at = feedback_at and h.response_ms is not null) <> 1 then
    raise exception 'Review feedback did not schedule exactly one lapse outcome';
  end if;
  perform public.advance_review_session(active_review, 1, 'next');
  result := public.read_review_session(active_review);
  if result ->> 'phase' is distinct from 'result' or result ->> 'correct' is distinct from '0'
    or public.review_overview() ->> 'due_count' is distinct from '1' then
    raise exception 'Review did not finish correctly or failed to preserve the remaining due word: %', result;
  end if;
  perform pg_temp.expect_schedule(bob, senses[2], 0, '2h', checked + interval '2 hours', false);
  next_review := public.start_review_session();
  if next_review is null or next_review = active_review
    or public.read_review_session(next_review) ->> 'prompt' is distinct from 'Учебный стимул 2' then
    raise exception 'The unselected word did not carry over into the next review session';
  end if;
end
$$;

-- SPEC §7 p.4: Mastered applies to A1, A2 and B1 words; the level comes from the word's dictionary
-- entry. SPEC §17: until the Beginner dictionary is approved, its level is a configurable value, so
-- an administrator maps course levels to CEFR. There is no default mapping, and an explicit CEFR wins.
create function pg_temp.run_to_monthly(learner uuid, version uuid, sense uuid, label text,
  started timestamptz) returns timestamptz
language plpgsql as $$
declare
  due timestamptz := started + interval '2 hours';
  steps interval[] := array['2 days', '7 days', '30 days']::interval[];
begin
  perform private.apply_review_outcome(learner, version, 'initial', label || '-initial',
    started, 'correct', 'unavailable', 800);
  for step in 1..4 loop
    perform private.apply_review_outcome(learner, version, 'review', label || '-review-' || step,
      due, 'correct', 'unavailable', 800);
    if step < 4 then due := due + steps[step]; end if;
  end loop;
  return due;
end
$$;

create function pg_temp.mastered_at(learner uuid, sense uuid) returns timestamptz
language sql as $$
  select w.mastered_at from public.learner_word_state w
    where w.student_id = learner and w.sense_id = sense and w.next_due_at is null
$$;

-- Without a mapping, a Beginner word without CEFR keeps returning every 60 days (current behaviour).
do $$
declare
  dana uuid := gen_random_uuid();
  admin_id uuid := '00000000-0000-4000-8000-000000000005';
  batch uuid := gen_random_uuid();
  sense uuid := gen_random_uuid();
  version uuid := gen_random_uuid();
  monthly timestamptz;
begin
  if to_regclass('public.review_level_cefr') is not null then
    execute 'delete from public.review_level_cefr where true';
  end if;
  insert into auth.users(id, email) values (dana, dana || '@example.test');
  insert into public.profiles(id, display_name) values (dana, 'Review test D');
  insert into public.user_roles values (dana, 'student');
  insert into public.vocabulary_imports(id, owner_id, file_hash, rows, committed_at)
    values (batch, admin_id, md5(batch::text) || md5(batch::text), '[]', now());
  insert into public.word_senses(id, word_key, sense_key) values (sense, sense::text, 'primary');
  insert into public.word_versions(id, sense_id, version, import_id, content)
    values (version, sense, 1, batch, jsonb_build_object('level', 'Beginner', 'day', 1,
      'word', 'lantern', 'translation', 'Учебный стимул без CEFR'));
  monthly := pg_temp.run_to_monthly(dana, version, sense, 'dana', now() - interval '200 days');
  perform pg_temp.expect_schedule(dana, sense, 4, '60d', monthly + interval '60 days', false);
  perform set_config('review_test.unmapped_learner', dana::text, true);
  perform set_config('review_test.unmapped_sense', sense::text, true);
  perform set_config('review_test.unmapped_version', version::text, true);
  perform set_config('review_test.unmapped_due', (monthly + interval '60 days')::text, true);
end
$$;

-- After the administrator maps Beginner to A1, the same word masters like an A1 word.
do $$
declare
  dana uuid := current_setting('review_test.unmapped_learner')::uuid;
  dana_sense uuid := current_setting('review_test.unmapped_sense')::uuid;
  dana_version uuid := current_setting('review_test.unmapped_version')::uuid;
  dana_due timestamptz := current_setting('review_test.unmapped_due')::timestamptz;
  erin uuid := gen_random_uuid();
  admin_id uuid := '00000000-0000-4000-8000-000000000005';
  admin_session uuid := gen_random_uuid();
  erin_session uuid := gen_random_uuid();
  batch uuid := gen_random_uuid();
  senses uuid[] := array[gen_random_uuid(), gen_random_uuid(), gen_random_uuid()];
  versions uuid[] := array[gen_random_uuid(), gen_random_uuid(), gen_random_uuid()];
  contents jsonb[] := array[
    '{"level": "Beginner", "day": 1, "word": "candle", "translation": "Без CEFR"}',
    '{"level": "Beginner", "cefr": "A1", "day": 1, "word": "pillow", "translation": "CEFR A1"}',
    '{"level": "Beginner", "cefr": "B2", "day": 1, "word": "harbour", "translation": "CEFR B2"}'
  ]::jsonb[];
  monthly timestamptz;
  started timestamptz := now() - interval '200 days';
  result jsonb;
begin
  insert into auth.users(id, email) values (erin, erin || '@example.test');
  insert into public.profiles(id, display_name) values (erin, 'Review test E');
  insert into public.user_roles values (erin, 'student');
  insert into auth.sessions(id, user_id) values (admin_session, admin_id), (erin_session, erin);
  insert into public.vocabulary_imports(id, owner_id, file_hash, rows, committed_at)
    values (batch, admin_id, md5(batch::text) || md5(batch::text), '[]', now());
  for i in 1..3 loop
    insert into public.word_senses(id, word_key, sense_key) values (senses[i], senses[i]::text, 'primary');
    insert into public.word_versions(id, sense_id, version, import_id, content)
      values (versions[i], senses[i], 1, batch, contents[i]);
  end loop;

  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', erin, 'session_id', erin_session, 'role', 'authenticated')::text, true);
  begin
    perform public.update_review_level_mapping('[{"level": "Beginner", "cefr": "A1"}]');
    raise exception 'A learner changed the level mapping';
  exception when insufficient_privilege then null;
  end;
  begin
    perform public.get_review_level_mapping();
    raise exception 'A learner read the level mapping';
  exception when insufficient_privilege then null;
  end;

  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', admin_id, 'session_id', admin_session, 'role', 'authenticated')::text, true);
  if public.get_review_level_mapping() is distinct from '[]'::jsonb then
    raise exception 'A level mapping exists by default: %', public.get_review_level_mapping();
  end if;
  begin
    perform public.update_review_level_mapping('[{"level": "Beginner", "cefr": "D1"}]');
    raise exception 'The level mapping accepted a value outside A1-C2';
  exception when invalid_parameter_value then null;
  end;
  begin
    perform public.update_review_level_mapping(
      '[{"level": "Beginner", "cefr": "A1"}, {"level": " beginner ", "cefr": "A2"}]');
    raise exception 'The level mapping accepted the same level twice';
  exception when invalid_parameter_value then null;
  end;
  begin
    perform public.update_review_level_mapping('[{"level": "  ", "cefr": "A1"}]');
    raise exception 'The level mapping accepted an empty level';
  exception when invalid_parameter_value then null;
  end;
  perform public.update_review_level_mapping('[{"level": " beginner ", "cefr": "a1"}]');
  result := public.get_review_level_mapping();
  if result is distinct from '[{"level": "beginner", "cefr": "A1"}]'::jsonb then
    raise exception 'Unexpected stored level mapping: %', result;
  end if;
  if not exists (select 1 from public.audit_logs l where l.relation_name = 'review_level_cefr'
    and l.operation = 'INSERT' and l.actor_id = admin_id) then
    raise exception 'A level mapping change was not audited';
  end if;

  -- The mapped Beginner word (no CEFR) and an explicit A1 word master on the same path.
  monthly := pg_temp.run_to_monthly(erin, versions[1], senses[1], 'erin-mapped', started);
  if pg_temp.mastered_at(erin, senses[1]) is distinct from monthly then
    raise exception 'A Beginner word mapped to A1 did not master after its monthly review';
  end if;
  monthly := pg_temp.run_to_monthly(erin, versions[2], senses[2], 'erin-a1', started);
  if pg_temp.mastered_at(erin, senses[2]) is distinct from monthly then
    raise exception 'An A1 word did not master after its monthly review';
  end if;
  -- An explicit CEFR on the word overrides the course-level mapping.
  monthly := pg_temp.run_to_monthly(erin, versions[3], senses[3], 'erin-b2', started);
  perform pg_temp.expect_schedule(erin, senses[3], 4, '60d', monthly + interval '60 days', false);
  -- A word already returning every 60 days masters at its next successful review once mapped.
  perform private.apply_review_outcome(dana, dana_version, 'review', 'dana-sixty',
    dana_due, 'correct', 'unavailable', 800);
  if pg_temp.mastered_at(dana, dana_sense) is distinct from dana_due then
    raise exception 'A mapped Beginner word in the 60-day cycle did not master';
  end if;

  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', admin_id, 'session_id', admin_session, 'role', 'authenticated')::text, true);
  perform public.update_review_level_mapping('[]');
  if public.get_review_level_mapping() is distinct from '[]'::jsonb then
    raise exception 'Clearing the level mapping left entries behind';
  end if;
end
$$;

-- Open audit fixes 1 & 2:
-- (1a) Words with a pending correction are excluded from start_review_session.
-- (1b) A review answer after a correction round started during the session is not independent.
-- (2) correction_write pushes a weak word's next_due_at to now() + short_minutes.
do $$
declare
  alice uuid := '00000000-0000-4000-8000-000000000001';
  admin_id uuid := '00000000-0000-4000-8000-000000000005';
  alice_session uuid := gen_random_uuid();
  grp uuid := gen_random_uuid();
  asgn uuid := gen_random_uuid();
  batch uuid;
  s_pending uuid;
  v_pending uuid;
  s_free uuid;
  v_free uuid;
  rev_id uuid;
  due_before timestamptz;
  due_after timestamptz;
  stage_before integer;
  succ_before integer;
  stage_after integer;
  succ_after integer;
  short_mins integer;
  today date := (now() at time zone 'Asia/Tashkent')::date;
begin
  insert into auth.sessions(id, user_id) values (alice_session, alice);
  insert into public.groups(id, name, level, starts_on) values (grp, 'Audit fix group', 'Fixture', today - 2);
  insert into public.enrollments(group_id, student_id, enrolled_on) values (grp, alice, today - 2);

  insert into public.vocabulary_imports(owner_id, file_hash, rows, committed_at)
    values (admin_id, md5(grp::text) || md5(grp::text), '[]', now()) returning id into batch;

  insert into public.word_senses(word_key, sense_key) values (grp || '-pend', 'fix') returning id into s_pending;
  insert into public.word_versions(sense_id, version, import_id, content)
    values (s_pending, 1, batch, jsonb_build_object('word', 'alpha', 'translation', 'Альфа-тест', 'unit', 'U1', 'level', 'A1', 'day', 1))
    returning id into v_pending;

  insert into public.word_senses(word_key, sense_key) values (grp || '-free', 'fix') returning id into s_free;
  insert into public.word_versions(sense_id, version, import_id, content)
    values (s_free, 1, batch, jsonb_build_object('word', 'beta', 'translation', 'Бета-тест', 'unit', 'U1', 'level', 'A1', 'day', 1))
    returning id into v_free;

  -- Close any active review session for Alice and clear other due words so selection is deterministic.
  update public.review_sessions set finished_at = now() where student_id = alice and finished_at is null;
  update public.learner_word_state set next_due_at = now() + interval '10 days'
    where student_id = alice and next_due_at is not null;

  -- Create an incomplete assignment whose check is finished (failed 0/1) so s_pending awaits correction.
  insert into public.assignments(id, student_id, group_id, assigned_on, study_day, deadline_at, completed_at)
    values (asgn, alice, grp, today, 1, now() + interval '1 day', null);
  insert into public.assignment_items(assignment_id, position, word_version_id) values (asgn, 1, v_pending);
  insert into public.assignment_checks(assignment_id, current_question, finished_at)
    values (asgn, 1, now() - interval '3 hours');
  insert into public.assignment_check_questions(
    assignment_id, question, item_position, raw_answer, normalized_answer, verdict, answered_at,
    pronunciation_status, pronunciation_recorded_at
  ) values (
    asgn, 1, 1, 'wrong', 'wrong', 'incorrect', now() - interval '3 hours',
    'unavailable', now() - interval '3 hours'
  );

  -- Make both s_pending and s_free due now (s_pending is weak and overdue since 1h ago).
  due_before := now() - interval '1 hour';
  insert into public.learner_word_state(student_id, sense_id, word_version_id, stage, next_due_at, next_interval, weak, last_checked_at)
    values (alice, s_pending, v_pending, 1, due_before, '2h', true, now() - interval '3 hours')
    on conflict (student_id, sense_id) do update
      set next_due_at = excluded.next_due_at, next_interval = '2h', weak = true, stage = 1;
  insert into public.learner_word_state(student_id, sense_id, word_version_id, stage, next_due_at, next_interval, weak, last_checked_at)
    values (alice, s_free, v_free, 1, due_before, '2d', false, now() - interval '3 days')
    on conflict (student_id, sense_id) do update
      set next_due_at = excluded.next_due_at, next_interval = '2d', weak = false, stage = 1;

  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', alice, 'session_id', alice_session, 'role', 'authenticated')::text, true);

  -- (1a) start_review_session must exclude s_pending and pick only s_free.
  rev_id := public.start_review_session();
  if rev_id is null then
    raise exception 'start_review_session returned null when s_free was due';
  end if;
  if exists (select 1 from public.review_session_questions q where q.session_id = rev_id and q.word_version_id = v_pending) then
    raise exception 'start_review_session included a word with a pending correction';
  end if;
  if not exists (select 1 from public.review_session_questions q where q.session_id = rev_id and q.word_version_id = v_free) then
    raise exception 'start_review_session did not include the eligible word s_free';
  end if;

  -- Finish that review session cleanly.
  update public.review_sessions set finished_at = now() where id = rev_id;

  -- (2) Starting correction and submitting correction_write pushes s_pending.next_due_at to now() + short_minutes.
  select s.short_minutes into strict short_mins from public.review_settings s where s.id;
  perform public.advance_assignment_followup(asgn, 1, 0, 'start_correction');
  perform public.advance_assignment_followup(asgn, 1, 1, 'correction_write', 'alpha');
  select w.next_due_at into due_after from public.learner_word_state w
    where w.student_id = alice and w.sense_id = s_pending;
  if due_after < now() + make_interval(mins => short_mins - 1) then
    raise exception 'correction_write did not push weak word due time to now()+short_minutes: %', due_after;
  end if;

  -- (1b) A review session that already contained s_pending before a correction round started:
  -- answering it in review after correction started must NOT count as independent or advance stage.
  update public.learner_word_state set stage = 1, next_due_at = now() - interval '10 minutes',
    next_interval = '2d', weak = false, independent_successes = 2
    where student_id = alice and sense_id = s_pending;
  select w.stage, w.independent_successes into stage_before, succ_before
    from public.learner_word_state w where w.student_id = alice and w.sense_id = s_pending;

  rev_id := gen_random_uuid();
  insert into public.review_sessions(id, student_id, started_at, current_question)
    values (rev_id, alice, now() - interval '10 minutes', 1);
  insert into public.review_session_questions(session_id, question, word_version_id, presented_at)
    values (rev_id, 1, v_pending, now() - interval '10 minutes');

  -- Round 1's started_at is now() (between review started_at and checked_at).
  perform public.advance_review_session(rev_id, 1, 'write', 'alpha');
  perform public.advance_review_session(rev_id, 1, 'unavailable');

  select w.stage, w.independent_successes into stage_after, succ_after
    from public.learner_word_state w where w.student_id = alice and w.sense_id = s_pending;
  if stage_after <> stage_before or succ_after <> succ_before then
    raise exception 'Review answer after concurrent correction was treated as independent: stage %->%, succ %->%',
      stage_before, stage_after, succ_before, succ_after;
  end if;
end
$$;
rollback;
