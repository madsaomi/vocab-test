-- Transactional fixture: a Thursday start, a Friday start and a missed weekend run.
begin;
do $$
declare
  alice uuid := '00000000-0000-4000-8000-000000000001';
  bob uuid := '00000000-0000-4000-8000-000000000002';
  admin_id uuid := '00000000-0000-4000-8000-000000000005';
  first_group uuid := gen_random_uuid();
  second_group uuid := gen_random_uuid();
  batch uuid;
  sense uuid;
  original uuid;
  big_group uuid := gen_random_uuid();
begin
  insert into public.groups(id,name,level,starts_on) values
    (first_group,'A','SQL fixture','2099-01-01'),(second_group,'B','SQL fixture','2099-01-02');
  insert into public.enrollments(group_id,student_id,enrolled_on) values
    (first_group,alice,'2099-01-01'),(second_group,bob,'2099-01-02');
  insert into public.vocabulary_imports(owner_id,file_hash,rows,committed_at)
    values(admin_id,repeat('e',64),'[]',now()) returning id into batch;
  for day_number in 1..2 loop
    insert into public.word_senses(word_key,sense_key) values ('fixture-'||day_number,'one') returning id into sense;
    insert into public.word_versions(sense_id,version,import_id,content) values
      (sense,1,batch,jsonb_build_object('level','SQL fixture','day',day_number,'word','first','translation','первый'))
      returning id into original;
  end loop;
  perform private.issue_assignments(alice,'2099-01-04');
  perform private.issue_assignments(bob,'2099-01-04');
  if (select count(*) from public.assignments where group_id=first_group) <> 2 or
     (select count(*) from public.assignments where group_id=second_group) <> 1 or
     not exists(select 1 from public.assignments where group_id=first_group and study_day=2
       and deadline_at='2099-01-02 19:00:00+00' and assigned_on='2099-01-02') then
    raise exception 'Group day, weekend or deadline mismatch';
  end if;
  insert into public.word_versions(sense_id,version,import_id,content)
    select sense,2,batch,content || '{"translation":"исправлено"}' from public.word_versions where id=original;
  update public.groups set starts_on='2099-01-02' where id=first_group;
  perform private.issue_assignments(alice,'2099-01-04');
  if (select count(*) from public.assignments where group_id=first_group) <> 2 or
     not exists(select 1 from public.assignment_items i join public.assignments a on a.id=i.assignment_id
       where a.group_id=first_group and a.study_day=2 and i.word_version_id=original) then
    raise exception 'Assignment snapshot changed';
  end if;

  -- SPEC §5: the check covers the actual set of the assignment. A dictionary Day larger than
  -- words_per_day (default 10) must be issued whole, not skipped silently.
  insert into public.groups(id,name,level,starts_on) values (big_group,'C','SQL fixture big day','2099-01-05');
  insert into public.enrollments(group_id,student_id,enrolled_on) values (big_group,alice,'2099-01-05');
  for word_number in 1..11 loop
    insert into public.word_senses(word_key,sense_key) values ('fixture-big-'||word_number,'one') returning id into sense;
    insert into public.word_versions(sense_id,version,import_id,content) values
      (sense,1,batch,jsonb_build_object('level','SQL fixture big day','day',1,
        'word','big'||word_number,'translation','большой '||word_number));
  end loop;
  perform private.issue_assignments(alice,'2099-01-05');
  if (select count(*) from public.assignments where group_id=big_group and study_day=1) <> 1 or
     (select count(*) from public.assignment_items i join public.assignments a on a.id=i.assignment_id
       where a.group_id=big_group and a.study_day=1) <> 11 then
    raise exception 'Day larger than words_per_day was not issued with its whole set';
  end if;
end
$$;
rollback;
