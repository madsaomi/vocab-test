-- Test the learner workflow without leaving sessions, answers or vocabulary in the database.
begin isolation level repeatable read;
do $$
declare
  alice uuid := '00000000-0000-4000-8000-000000000001';
  bob uuid := '00000000-0000-4000-8000-000000000002';
  admin_id uuid := '00000000-0000-4000-8000-000000000005';
  alice_session uuid := gen_random_uuid();
  group_id uuid := gen_random_uuid();
  assigned uuid[] := array[gen_random_uuid(), gen_random_uuid()];
  foreign_assignment uuid := gen_random_uuid();
  today date := (now() at time zone 'Asia/Tashkent')::date;
  batch_id uuid;
  sense uuid;
  version_id uuid;
  words text[] := array['shop', 'ship', 'apple', 'plane', 'plant', 'orange', 'color'];
  prompts text[] := array['магазин', 'корабль', 'яблоко', 'самолёт', 'растение', 'апельсин', 'цвет'];
  audio_url text := 'https://example.test/pronunciation.ogg';
  image_url text := 'https://example.test/picture.webp';
  state jsonb;
  first_prompt jsonb;
  dashboard jsonb;
  answer text;
  verdict text;
  position integer;
  seen integer[];
  first_attempt jsonb;
  review_events_before_correction bigint;
begin
  insert into auth.sessions(id, user_id) values (alice_session, alice);
  insert into public.groups(id, name, level, starts_on)
    values (group_id, 'Assessment fixture', 'Assessment fixture', today - 1);
  insert into public.assignments(id, student_id, group_id, assigned_on, study_day, deadline_at) values
    (assigned[1], alice, group_id, today - 1, 1, today::timestamp at time zone 'Asia/Tashkent'),
    (assigned[2], alice, group_id, today, 2, (today + 1)::timestamp at time zone 'Asia/Tashkent'),
    (foreign_assignment, bob, group_id, today, 2, (today + 1)::timestamp at time zone 'Asia/Tashkent');
  insert into public.vocabulary_imports(owner_id, file_hash, rows, committed_at)
    values (admin_id, md5(group_id::text) || md5(group_id::text), '[]', now()) returning id into batch_id;
  for i in 1..cardinality(words) loop
    insert into public.word_senses(word_key, sense_key)
      values ('assessment-fixture-' || group_id || '-' || i, 'primary') returning id into sense;
    insert into public.word_versions(sense_id, version, import_id, content)
      values (sense, 1, batch_id, jsonb_build_object(
        'word', words[i], 'translation', prompts[i],
        'part_of_speech', 'noun', 'definition', 'Synthetic definition.',
        'example_1', 'Synthetic example.', 'audio', audio_url, 'image', image_url,
        'alternative_answers', case when words[i] = 'color' then jsonb_build_array('colour') else '[]'::jsonb end
      )) returning id into version_id;
    insert into public.assignment_items(assignment_id, position, word_version_id) values
      (assigned[1], i, version_id), (assigned[2], i, version_id), (foreign_assignment, i, version_id);
    if words[i] in ('apple', 'plane') then
      insert into public.approved_spelling_variants(sense_id, spelling)
        values (sense, case when words[i] = 'apple' then 'appke' else 'plant' end);
    end if;
  end loop;

  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', alice, 'session_id', alice_session, 'role', 'authenticated')::text, true);
  state := public.my_assignment_study(assigned[1]);
  if state #>> '{words,0,word}' is distinct from 'shop'
    or state #>> '{words,0,translation}' is distinct from prompts[1]
    or state #>> '{words,0,part_of_speech}' is distinct from 'noun'
    or state #>> '{words,0,definition}' is distinct from 'Synthetic definition.'
    or state #>> '{words,0,example_1}' is distinct from 'Synthetic example.'
    or state #>> '{words,0,image}' is distinct from image_url
    or state #>> '{words,0,audio}' is distinct from audio_url then
    raise exception 'Study card is incomplete: %', state;
  end if;
  if public.my_assignment_study(foreign_assignment) is not null then
    raise exception 'A learner can read another learner''s study materials';
  end if;
  begin
    perform public.read_assignment_check(foreign_assignment);
    raise exception 'A learner can read somebody else''s check';
  exception when insufficient_privilege then null;
  end;
  begin
    perform public.advance_assignment_check(foreign_assignment, 0, 'start');
    raise exception 'A learner can start somebody else''s check';
  exception when insufficient_privilege then null;
  end;

  for round in 1..cardinality(assigned) loop
    state := public.read_assignment_check(assigned[round]);
    if state ->> 'phase' is distinct from 'ready' then raise exception 'Unexpected initial state: %', state; end if;
    perform public.advance_assignment_check(assigned[round], 0, 'start');
    select public.read_assignment_check(assigned[round]) into first_prompt;
    perform public.advance_assignment_check(assigned[round], 0, 'start');
    if public.read_assignment_check(assigned[round]) is distinct from first_prompt then
      raise exception 'Repeated start reset the check';
    end if;
    perform public.advance_assignment_check(assigned[round], 1, 'unavailable');
    perform public.advance_assignment_check(assigned[round], 1, 'next');
    if public.read_assignment_check(assigned[round]) is distinct from first_prompt then
      raise exception 'A question can be skipped before its first written answer';
    end if;
    begin
      perform public.my_assignment_study(assigned[round]);
      raise exception 'Study materials leaked during an active check';
    exception when object_not_in_prerequisite_state then null;
    end;
    select entry into dashboard
    from jsonb_array_elements(public.my_daily_work()->'assignments') as entries(entry)
    where entry ->> 'id' = assigned[round]::text;
    if dashboard ->> 'word_count' is distinct from '7'
      or dashboard ->> 'assessment_started' is distinct from 'true' or dashboard ? 'words' then
      raise exception 'Dashboard must link to the active check without including answers: %', dashboard;
    end if;

    seen := '{}';
    for q in 1..cardinality(words) loop
      state := public.read_assignment_check(assigned[round]);
      position := array_position(prompts, state ->> 'prompt');
      if state ->> 'phase' is distinct from 'question' or (state ->> 'question')::integer is distinct from q
        or position is null or position = any(seen) or state ?| array['expected', 'audio', 'verdict'] then
        raise exception 'Unexpected prompt or answer leaked at question %: %', q, state;
      end if;
      seen := array_append(seen, position);
      answer := case words[position]
        when 'shop' then 'ship'
        when 'apple' then ' APPKE '
        when 'plane' then case when round = 1 then 'plane' else 'plant' end
        when 'color' then ' COLOUR '
        else words[position]
      end;
      verdict := case
        when words[position] = 'apple' then 'spelling'
        when words[position] = 'shop' or (words[position] = 'plane' and round = 2) then 'incorrect'
        else 'correct'
      end;
      perform public.advance_assignment_check(assigned[round], q, 'write', answer);
      perform public.advance_assignment_check(assigned[round], q, 'write', 'overwritten');
      state := public.read_assignment_check(assigned[round]);
      if state ->> 'phase' is distinct from 'pronunciation' or state ->> 'answer' is distinct from answer
        or state ?| array['expected', 'audio', 'verdict'] then
        raise exception 'Written answer lost or feedback released before pronunciation: %', state;
      end if;
      perform public.advance_assignment_check(assigned[round], q, 'unavailable');
      state := public.read_assignment_check(assigned[round]);
      if state ->> 'phase' is distinct from 'feedback' or state ->> 'expected' is distinct from words[position]
        or state ->> 'audio' is distinct from audio_url or state ->> 'verdict' is distinct from verdict
        or state ->> 'pronunciation' is distinct from 'unavailable' then
        raise exception 'Wrong feedback at question % (expected verdict %): %', q, verdict, state;
      end if;
      if not exists (
        select 1 from public.assignment_check_questions item
        where item.assignment_id = assigned[round] and item.question = q and item.raw_answer = answer
          and item.normalized_answer = lower(btrim(answer)) and item.grading_reason is not null and item.answered_at is not null
      ) then
        raise exception 'Original answer, normalized answer or decision has not been saved';
      end if;
      perform public.advance_assignment_check(assigned[round], q, 'next');
    end loop;
    if seen = array[1,2,3,4,5,6,7] then raise exception 'Check duplicated the study order'; end if;

    state := public.read_assignment_check(assigned[round]);
    if state ->> 'phase' is distinct from 'result' or state ->> 'required' is distinct from '6'
      or state ->> 'total' is distinct from '7' or (state ->> 'correct')::integer is distinct from 7 - round
      or (state ->> 'passed')::boolean is distinct from (round = 1)
      or jsonb_array_length(state -> 'missed') is distinct from round + 1 then
      raise exception 'Wrong score or passing threshold: %', state;
    end if;
    if (select completed_at is not null from public.assignments where id = assigned[round])
      is distinct from (round = 1) then
      raise exception 'Assignment status does not match the result';
    end if;
    if public.my_assignment_study(assigned[round]) is null then
      raise exception 'Study materials did not reopen after the check';
    end if;
  end loop;

  select jsonb_agg(to_jsonb(q) order by question) into first_attempt
  from public.assignment_check_questions q where assignment_id = assigned[2];
  state := public.read_assignment_followup(assigned[2]);
  if state->>'phase' is distinct from 'result' or state->>'first_correct' is distinct from '5'
    or state->>'attempts' is distinct from '1' then
    raise exception 'Failed first result did not offer followup: %', state;
  end if;
  begin
    perform public.read_assignment_followup(foreign_assignment);
    raise exception 'Followup allowed for another learner';
  exception when insufficient_privilege then null;
  end;

  for followup in 1..3 loop
    if followup = 3 then
      if state->>'pause' is distinct from 'true'
        or (select completed_at from public.assignments where id = assigned[2]) is not null then
        raise exception 'Two unsuccessful followups did not offer a break: %', state;
      end if;
      perform public.advance_assignment_followup(assigned[2], followup, 0, 'start_correction');
      if public.read_assignment_followup(assigned[2]) is distinct from state then
        raise exception 'Starting a regular round bypassed the break';
      end if;
      perform public.advance_assignment_followup(assigned[2], followup, 0, 'resume_after_break');
    else
      perform public.advance_assignment_followup(assigned[2], followup, 0, 'start_correction');
    end if;
    state := public.read_assignment_followup(assigned[2]);
    select count(*) into review_events_before_correction from public.review_history h where h.student_id = alice;
    seen := '{}';
    while state->>'phase' = 'correction_question' loop
      position := array_position(prompts,state->>'prompt');
      if position is null or state ?| array['expected','audio'] then
        raise exception 'Correction question exposed the expected answer: %', state;
      end if;
      seen := array_append(seen,position);
      perform public.advance_assignment_followup(assigned[2],followup,(state->>'question')::integer,
        'correction_write',words[position]);
      state := public.read_assignment_followup(assigned[2]);
      if state->>'phase' is distinct from 'correction_feedback'
        or state->>'expected' is distinct from words[position] then
        raise exception 'Correction feedback was absent: %', state;
      end if;
      perform public.advance_assignment_followup(assigned[2],followup,(state->>'question')::integer,'correction_next');
      state := public.read_assignment_followup(assigned[2]);
    end loop;
    if state->>'phase' is distinct from 'retake_ready' or not (seen @> array[1,4]) then
      raise exception 'Correction did not cover the missed items: seen %, state %', seen, state;
    end if;
    if (select count(*) from public.review_history h where h.student_id = alice) <> review_events_before_correction then
      raise exception 'A guided correction was recorded as an independent review event';
    end if;

    perform public.advance_assignment_followup(assigned[2],followup,0,'start_retake');
    begin
      perform public.my_assignment_study(assigned[2]);
      raise exception 'Study materials exposed the answers during retake';
    exception when object_not_in_prerequisite_state then null;
    end;
    if public.read_assignment_check(assigned[2])->>'phase' is distinct from 'followup_active' then
      raise exception 'First result exposed earlier answer keys during retake';
    end if;
    seen := '{}';
    for q in 1..cardinality(words) loop
      state := public.read_assignment_followup(assigned[2]);
      position := array_position(prompts,state->>'prompt');
      if state->>'phase' is distinct from 'question' or (state->>'question')::integer is distinct from q
        or position is null or position = any(seen) or state ?| array['expected','audio','verdict'] then
        raise exception 'Unexpected or exposed retake question: %', state;
      end if;
      seen := array_append(seen,position);
      answer := case when followup < 3 and position in (1,4) then 'unrecognized' else words[position] end;
      perform public.advance_assignment_followup(assigned[2],followup,q,'write',answer);
      perform public.advance_assignment_followup(assigned[2],followup,q,'write','replayed');
      state := public.read_assignment_followup(assigned[2]);
      if state->>'phase' is distinct from 'pronunciation' or state->>'answer' is distinct from answer
        or state ?| array['expected','audio','verdict'] then
        raise exception 'Retake answer was replaced or appeared before pronunciation: %', state;
      end if;
      perform public.advance_assignment_followup(assigned[2],followup,q,'unavailable');
      state := public.read_assignment_followup(assigned[2]);
      if state->>'phase' is distinct from 'feedback' or state->>'expected' is distinct from words[position] then
        raise exception 'Retake failed to offer feedback: %', state;
      end if;
      perform public.advance_assignment_followup(assigned[2],followup,q,'next');
    end loop;
    state := public.read_assignment_followup(assigned[2]);
    if state->>'phase' is distinct from 'result' or state->>'first_correct' is distinct from '5'
      or state->>'required' is distinct from '6' or (state->>'attempts')::integer is distinct from followup + 1
      or (state->>'correct')::integer is distinct from (case when followup = 3 then 7 else 5 end)
      or (state->>'passed')::boolean is distinct from (followup = 3) then
      raise exception 'Correction affected a scored attempt or the result is wrong: %', state;
    end if;
  end loop;
  if (select completed_at is null from public.assignments where id = assigned[2])
    or (select jsonb_agg(to_jsonb(q) order by question)
        from public.assignment_check_questions q where assignment_id = assigned[2]) is distinct from first_attempt then
    raise exception 'Passing retake did not close the assignment or changed the first attempt';
  end if;
end
$$;
rollback;
