begin;
do $$
declare
  alice uuid := '00000000-0000-4000-8000-000000000001';
  bob uuid := '00000000-0000-4000-8000-000000000002';
  teacher uuid := '00000000-0000-4000-8000-000000000003';
  admin_id uuid := '00000000-0000-4000-8000-000000000005';
  alice_session uuid := gen_random_uuid();
  bob_session uuid := gen_random_uuid();
  teacher_session uuid := gen_random_uuid();
  group_id uuid := gen_random_uuid();
  assignment_id uuid := gen_random_uuid();
  today date := (now() at time zone 'Asia/Tashkent')::date;
  t0 timestamptz := now() - interval '5 minutes';
  batch uuid;
  sense uuid;
  version_id uuid;
  event_count integer;
  group_report jsonb;
  student_report jsonb;
  student_row jsonb;
begin
  insert into auth.sessions(id, user_id) values
    (alice_session, alice),
    (bob_session, bob),
    (teacher_session, teacher);

  insert into public.groups(id, name, level, starts_on) values
    (group_id, 'Focus telemetry group', 'Fixture', today - 1);
  insert into public.teacher_groups(teacher_id, group_id) values (teacher, group_id);
  insert into public.enrollments(group_id, student_id, enrolled_on) values (group_id, bob, today - 1);

  insert into public.assignments(id, student_id, group_id, assigned_on, study_day, deadline_at)
    values (assignment_id, bob, group_id, today, 1, (today + 1)::timestamp at time zone 'Asia/Tashkent');

  insert into public.vocabulary_imports(owner_id, file_hash, rows, committed_at)
    values (admin_id, md5(group_id::text) || md5(group_id::text), '[]', now()) returning id into batch;
  insert into public.word_senses(word_key, sense_key) values (group_id || '-1', 'fixture') returning id into sense;
  insert into public.word_versions(sense_id, version, import_id, content)
    values (sense, 1, batch, jsonb_build_object('word', 'focusword', 'translation', 'Фокус', 'unit', 'Unit 1', 'level', 'Fixture', 'day', 1))
    returning id into version_id;
  insert into public.assignment_items(assignment_id, position, word_version_id) values (assignment_id, 1, version_id);
  insert into public.assignment_checks(assignment_id, current_question, started_at, finished_at)
    values (assignment_id, 1, t0, t0 + interval '2 minutes');
  insert into public.assignment_check_questions(
    assignment_id, question, item_position, raw_answer, normalized_answer, verdict, answered_at,
    pronunciation_status, pronunciation_recorded_at
  ) values (assignment_id, 1, 1, 'focusword', 'focusword', 'correct', t0 + interval '1 minute', 'unavailable', t0 + interval '1 minute');

  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', bob, 'session_id', bob_session, 'role', 'authenticated')::text, true);

  perform public.record_focus_event('check', assignment_id, 0, 1, 'question', 'active_tick',
    t0, t0 + interval '45 seconds', 45000, 'tick-1');
  perform public.record_focus_event('check', assignment_id, 0, 1, 'question', 'visibility_hidden',
    t0 + interval '10 seconds', t0 + interval '22 seconds', 12000, 'away-1');
  -- Duplicate client_event_id must be idempotent
  perform public.record_focus_event('check', assignment_id, 0, 1, 'question', 'visibility_hidden',
    t0 + interval '10 seconds', t0 + interval '22 seconds', 12000, 'away-1');
  perform public.record_focus_event('check', assignment_id, 0, 1, 'question', 'window_blur',
    t0 + interval '30 seconds', t0 + interval '35 seconds', 5000, 'away-2');
  perform public.record_focus_event('check', assignment_id, 0, 1, 'question', 'pagehide',
    t0 + interval '40 seconds', t0 + interval '43 seconds', 3000, 'away-3');
  perform public.record_focus_event('check', assignment_id, 0, 1, 'question', 'paste_attempt',
    t0 + interval '50 seconds', t0 + interval '50 seconds', 0, 'paste-1');

  select count(*) into event_count from public.focus_events where session_id = assignment_id;
  if event_count <> 5 then
    raise exception 'Expected 5 deduplicated focus events, got %', event_count;
  end if;

  -- Another student cannot record focus events for Bob's assignment
  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', alice, 'session_id', alice_session, 'role', 'authenticated')::text, true);
  begin
    perform public.record_focus_event('check', assignment_id, 0, 1, 'question', 'visibility_hidden',
      t0, t0 + interval '5 seconds', 5000, 'forged-1');
    raise exception 'Foreign student recorded focus event';
  exception when insufficient_privilege then null;
  end;

  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', teacher, 'session_id', teacher_session, 'role', 'authenticated')::text, true);
  group_report := public.teacher_group_report(group_id, today - 1, today, bob);
  student_row := group_report #> '{students,0}';
  if student_row->>'first_correct' is distinct from '1'
    or student_row->>'first_total' is distinct from '1'
    or student_row->>'active_seconds' is distinct from '45'
    or student_row->>'away_seconds' is distinct from '20'
    or student_row->>'interruptions' is distinct from '3'
    or student_row->>'paste_attempts' is distinct from '1'
    or student_row->>'suggest_oral_check' is distinct from 'true' then
    raise exception 'Unexpected teacher group focus metrics: %', student_row;
  end if;

  student_report := public.teacher_student_report(group_id, bob, today - 1, today);
  if student_report #>> '{focus_summary,active_seconds}' is distinct from '45'
    or student_report #>> '{focus_summary,away_seconds}' is distinct from '20'
    or student_report #>> '{focus_summary,interruptions}' is distinct from '3'
    or student_report #>> '{focus_summary,paste_attempts}' is distinct from '1'
    or student_report #>> '{focus_summary,suggest_oral_check}' is distinct from 'true'
    or jsonb_array_length(student_report->'focus_events') <> 4 then
    raise exception 'Unexpected teacher student focus report: %', student_report;
  end if;
end $$;
rollback;
