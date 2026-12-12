begin;
do $$
declare
  teacher uuid := '00000000-0000-4000-8000-000000000003';
  manager uuid := '00000000-0000-4000-8000-000000000004';
  bob uuid := '00000000-0000-4000-8000-000000000002';
  admin_id uuid := '00000000-0000-4000-8000-000000000005';
  teacher_session uuid := gen_random_uuid();
  manager_session uuid := gen_random_uuid();
  group_id uuid := gen_random_uuid();
  other_group uuid := gen_random_uuid();
  completed uuid := gen_random_uuid();
  overdue uuid := gen_random_uuid();
  pending uuid := gen_random_uuid();
  foreign_assignment uuid := gen_random_uuid();
  today date := (now() at time zone 'Asia/Tashkent')::date;
  checked timestamptz := (today - 2)::timestamp at time zone 'Asia/Tashkent';
  batch uuid;
  sense uuid;
  version_id uuid;
  chosen uuid;
  foreign_version uuid;
  first_verdict text;
  retake_verdict text;
  report jsonb;
  row_data jsonb;
  original_metrics jsonb;
  oral_id uuid;
  oral_data jsonb;
  results jsonb;
  alice uuid := '00000000-0000-4000-8000-000000000001';
  large_group uuid := gen_random_uuid();
  small_group uuid := gen_random_uuid();
  large_assignment uuid := gen_random_uuid();
  small_assignment uuid := gen_random_uuid();
begin
  insert into auth.sessions(id,user_id) values (teacher_session,teacher),(manager_session,manager);
  insert into public.groups(id,name,level,starts_on,manager_id) values
    (group_id,'Report group','Fixture',today-3,manager),
    (other_group,'Out of scope','Fixture',today-3,null);
  insert into public.teacher_groups (teacher_id,group_id) values (teacher,group_id);
  insert into public.enrollments(group_id,student_id,enrolled_on) values
    (group_id,bob,today-3),(other_group,bob,today-3);
  insert into public.assignments(id,student_id,group_id,assigned_on,study_day,deadline_at,completed_at) values
    (completed,bob,group_id,today-3,1,checked,checked + interval '1 hour'),
    (overdue,bob,group_id,today-2,2,(today-1)::timestamp at time zone 'Asia/Tashkent',null),
    (pending,bob,group_id,today,3,(today+1)::timestamp at time zone 'Asia/Tashkent',null),
    (foreign_assignment,bob,other_group,today-2,2,(today-1)::timestamp at time zone 'Asia/Tashkent',null);
  insert into public.vocabulary_imports(owner_id,file_hash,rows,committed_at)
    values (admin_id,md5(group_id::text)||md5(group_id::text),'[]',now()) returning id into batch;
  insert into public.assignment_checks(assignment_id,current_question,started_at,finished_at)
    values (completed,10,checked,checked + interval '30 minutes');
  insert into public.assignment_followup_rounds(assignment_id,round_number,phase,current_question,finished_at,correct_count)
    values (completed,1,'finished',10,checked + interval '1 hour',8);

  for i in 1..15 loop
    insert into public.word_senses(word_key,sense_key) values (group_id || '-' || i, 'fixture') returning id into sense;
    insert into public.word_versions(sense_id,version,import_id,content)
      values (sense,1,batch,jsonb_build_object(
        'word','fixtureword' || i,'translation','Тестовый стимул ' || i,
        'unit',case when i <= 5 then 'Unit 1' else 'Unit 2' end,'level','Fixture','day',1
      )) returning id into version_id;
    if i <= 10 then
      if i = 1 then chosen := version_id; end if;
      first_verdict := case when i <= 7 then 'correct' else 'incorrect' end;
      retake_verdict := case when i <= 8 then 'correct' else 'incorrect' end;
      insert into public.assignment_items(assignment_id,position,word_version_id) values (completed,i,version_id);
      insert into public.assignment_check_questions(
        assignment_id,question,item_position,raw_answer,normalized_answer,verdict,answered_at,
        pronunciation_status,pronunciation_recorded_at
      ) values (completed,i,i,'first input','first input',first_verdict,checked,
        case when i <= 2 then 'correct' when i = 9 then 'issue' else 'unavailable' end,checked);
      insert into public.assignment_followup_questions(
        assignment_id,round_number,kind,question,item_position,raw_answer,normalized_answer,verdict,answered_at,
        pronunciation_status,pronunciation_recorded_at
      ) values (completed,1,'retake',i,i,'retake input','retake input',retake_verdict,checked,'unavailable',checked);
      perform private.apply_review_outcome(bob,version_id,'initial',completed || ':' || i,checked,
        first_verdict,case when i <= 2 then 'correct' when i = 9 then 'issue' else 'unavailable' end,null);
      perform private.apply_review_outcome(bob,version_id,'retake',completed || ':1:' || i,checked + interval '1 hour',
        retake_verdict,'unavailable',null);
    elsif i <= 14 then
      insert into public.assignment_items(assignment_id,position,word_version_id) values (overdue,i-10,version_id);
    else
      foreign_version := version_id;
      insert into public.assignment_items(assignment_id,position,word_version_id) values (foreign_assignment,1,version_id);
    end if;
  end loop;
  perform private.apply_review_outcome(bob,chosen,'review',gen_random_uuid()::text || '/1',
    checked + interval '4 hours','correct','unavailable',220);
  perform private.apply_review_outcome(bob,foreign_version,'review',gen_random_uuid()::text || '/1',
    checked + interval '4 hours','incorrect','unavailable',220);

  perform set_config('request.jwt.claims',
    jsonb_build_object('sub',teacher,'session_id',teacher_session,'role','authenticated')::text,true);
  report := public.teacher_group_report(group_id,today-7,today,bob);
  row_data := report #> '{students,0}';
  if row_data->>'first_correct' is distinct from '7' or row_data->>'first_total' is distinct from '10'
    or row_data->>'final_correct' is distinct from '8' or row_data->>'final_total' is distinct from '10'
    or row_data->>'review_correct' is distinct from '1' or row_data->>'review_total' is distinct from '1'
    or row_data->>'assigned' is distinct from '3' or row_data->>'due' is distinct from '2'
    or row_data->>'completed_due' is distinct from '1' or row_data->>'overdue' is distinct from '1'
    -- Exact pronunciation: 2 accepted + 1 issue are graded; 10 retakes and 1 review plus 7 first answers are not.
    or row_data->>'pronunciation_correct' is distinct from '2' or row_data->>'pronunciation_issues' is distinct from '1'
    or row_data->>'pronunciation_unavailable' is distinct from '18' then
    raise exception 'Incorrect or unscoped teacher aggregation: %', report;
  end if;
  original_metrics := row_data;
  report := public.teacher_group_report(group_id,today-7,today,bob,'Unit 2','completed');
  if report #>> '{students,0,assigned}' is distinct from '1'
    or report #>> '{students,0,first_correct}' is distinct from '2'
    or report #>> '{students,0,first_total}' is distinct from '5' then
    raise exception 'Incorrect group unit and status filtering: %', report;
  end if;
  report := public.teacher_student_report(group_id,bob,today-7,today);
  if jsonb_array_length(report->'assignments') <> 3 or jsonb_array_length(report->'problem_words') <> 3
    or jsonb_array_length(report->'attempts') <> 21
    or report->'pronunciation_summary' is distinct from '{"correct":2,"issues":1,"unavailable":18}'::jsonb
    or not exists(select 1 from jsonb_array_elements(report->'attempts') a where a->>'answer' = 'first input') then
    raise exception 'Missing or unscoped detail: %', report;
  end if;
  begin
    perform public.teacher_group_report(other_group,today-7,today,bob);
    raise exception 'Teacher read an unassigned group';
  exception when insufficient_privilege then null;
  end;
  begin
    perform public.start_oral_check(other_group,bob);
    raise exception 'Teacher started a check in an unassigned group';
  exception when insufficient_privilege then null;
  end;

  oral_id := public.start_oral_check(group_id,bob);
  if oral_id is null or public.start_oral_check(group_id,bob) is distinct from oral_id then
    raise exception 'Oral check did not start or duplicate draft was created';
  end if;
  oral_data := public.read_oral_check(oral_id);
  -- SPEC §9: 10–15 words; this pool has 14 unique prompts, so all of them are used.
  if jsonb_array_length(oral_data->'items') <> 14
    or not exists(select 1 from jsonb_array_elements(oral_data->'items') i where i->>'selection' = 'weak')
    or not exists(select 1 from jsonb_array_elements(oral_data->'items') i where i->>'selection' = 'established') then
    raise exception 'Oral sample must mix weak and established words: %', oral_data;
  end if;
  select jsonb_agg(jsonb_build_object('position', i->'position', 'result', 'correct',
    'pronunciation', 'clear', 'spelling', 'not_checked', 'note', 'Тест'))
    into results from jsonb_array_elements(oral_data->'items') i;
  perform public.finish_oral_check(oral_id,results);
  oral_data := public.read_oral_checks(group_id,bob);
  if oral_data #>> '{checks,0,correct}' is distinct from '14'
    or (public.teacher_group_report(group_id,today-7,today,bob) #> '{students,0}') is distinct from original_metrics then
    raise exception 'Manual result was not saved separately';
  end if;

  -- SPEC §9: a pool larger than 15 yields exactly 15 words, about half weak and half established,
  -- without duplicates, and every position (13–15 included) can be saved.
  insert into public.groups(id,name,level,starts_on,manager_id) values
    (large_group,'Oral large','Fixture',today-3,manager),(small_group,'Oral small','Fixture',today-3,manager);
  insert into public.teacher_groups(teacher_id,group_id) values (teacher,large_group),(teacher,small_group);
  insert into public.enrollments(group_id,student_id,enrolled_on) values
    (large_group,alice,today-3),(small_group,alice,today-3);
  insert into public.assignments(id,student_id,group_id,assigned_on,study_day,deadline_at,completed_at) values
    (large_assignment,alice,large_group,today-2,1,(today-1)::timestamp at time zone 'Asia/Tashkent',checked),
    (small_assignment,alice,small_group,today-2,1,(today-1)::timestamp at time zone 'Asia/Tashkent',null);
  insert into public.assignment_checks(assignment_id,current_question,started_at,finished_at)
    values (large_assignment,20,checked,checked + interval '30 minutes');
  for i in 1..23 loop
    insert into public.word_senses(word_key,sense_key) values (large_group || '-' || i, 'fixture') returning id into sense;
    insert into public.word_versions(sense_id,version,import_id,content)
      values (sense,1,batch,jsonb_build_object('word','oralword' || i,'translation','Устный стимул ' || i,
        'unit','Unit 1','level','Fixture','day',1)) returning id into version_id;
    if i <= 20 then
      insert into public.assignment_items(assignment_id,position,word_version_id) values (large_assignment,i,version_id);
      insert into public.assignment_check_questions(
        assignment_id,question,item_position,raw_answer,normalized_answer,verdict,answered_at,
        pronunciation_status,pronunciation_recorded_at
      ) values (large_assignment,i,i,'input','input',case when i <= 10 then 'incorrect' else 'correct' end,
        checked,'unavailable',checked);
    else
      insert into public.assignment_items(assignment_id,position,word_version_id) values (small_assignment,i-20,version_id);
    end if;
  end loop;

  oral_id := public.start_oral_check(large_group,alice);
  oral_data := public.read_oral_check(oral_id);
  if jsonb_array_length(oral_data->'items') <> 15
    or (select count(distinct i->>'word_version_id') from jsonb_array_elements(oral_data->'items') i) <> 15
    or (select count(*) from jsonb_array_elements(oral_data->'items') i where i->>'selection' = 'weak') < 7
    or (select count(*) from jsonb_array_elements(oral_data->'items') i where i->>'selection' = 'established') < 7 then
    raise exception 'Oral sample must hold 15 words split about half weak, half established: %', oral_data;
  end if;
  select jsonb_agg(jsonb_build_object('position', i->'position', 'result', 'correct'))
    into results from jsonb_array_elements(oral_data->'items') i;
  perform public.finish_oral_check(oral_id,results);
  if public.read_oral_checks(large_group,alice) #>> '{checks,0,correct}' is distinct from '15' then
    raise exception 'A 15-word oral check could not be saved';
  end if;

  -- SPEC §9 does not cover a pool below 10: the check is still generated from every available word.
  oral_id := public.start_oral_check(small_group,alice);
  if oral_id is null or jsonb_array_length(public.read_oral_check(oral_id)->'items') <> 3 then
    raise exception 'A pool smaller than 10 words must still produce a check with all of them';
  end if;

  perform set_config('request.jwt.claims',
    jsonb_build_object('sub',manager,'session_id',manager_session,'role','authenticated')::text,true);
  report := public.manager_dashboard(today-7,today);
  if exists(select 1 from jsonb_array_elements(report->'assignments') a where a->>'id' = foreign_assignment::text)
    or not exists(select 1 from jsonb_array_elements(report->'assignments') a where a->>'id' = overdue::text and a->>'status' = 'overdue')
    or not exists(select 1 from jsonb_array_elements(report->'assignments') a where a->>'id' = pending::text and a->>'status' = 'pending')
    or not exists(select 1 from jsonb_array_elements(report->'assignments') a where a->>'id' = completed::text
      and a->>'status' = 'late' and a->>'correct' = '8') then
    raise exception 'Wrong manager scope or assignment status: %', report;
  end if;
  begin
    perform public.read_oral_check(oral_id);
    raise exception 'Manager read confidential oral check items';
  exception when insufficient_privilege then null;
  end;
end
$$;
rollback;
