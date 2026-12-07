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
rollback;
