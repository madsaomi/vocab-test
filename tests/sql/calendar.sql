-- Transactional fixture: calendar edits after work was issued must not renumber or back-date it.
-- 2099-01-05 is a Monday; each fixture level has one word per Day 1..14.
begin;
create function pg_temp.schedule(target uuid) returns text language sql as $$
  select coalesce(string_agg(to_char(a.assigned_on, 'MM-DD') || ':' || a.study_day, ','
    order by a.assigned_on, a.study_day), '') from public.assignments a where a.group_id = target $$;
create function pg_temp.snapshot(target uuid, through date) returns jsonb language sql as $$
  select coalesce(jsonb_agg(jsonb_build_object('id', a.id, 'on', a.assigned_on, 'day', a.study_day,
    'deadline', a.deadline_at, 'done', a.completed_at, 'items', (
      select jsonb_agg(jsonb_build_object('p', i.position, 'v', i.word_version_id) order by i.position)
      from public.assignment_items i where i.assignment_id = a.id)) order by a.id), '[]'::jsonb)
  from public.assignments a where a.group_id = target and a.assigned_on <= through $$;
create function pg_temp.counts(target uuid) returns text language sql as $$
  select (select count(*) from public.assignments a where a.group_id = target) || '/' ||
    (select count(*) from public.assignment_items i join public.assignments a on a.id = i.assignment_id
      where a.group_id = target) $$;

do $$
declare
  alice uuid := '00000000-0000-4000-8000-000000000001';
  bob uuid := '00000000-0000-4000-8000-000000000002';
  admin_id uuid := '00000000-0000-4000-8000-000000000005';
  batch uuid; sense uuid; tag text;
begin
  if extract(isodow from date '2099-01-05') <> 1 then raise exception 'Fixture Monday is wrong'; end if;
  update public.enrollments set withdrawn_at = now() where student_id in (alice, bob) and withdrawn_at is null;
  insert into public.vocabulary_imports(owner_id, file_hash, rows, committed_at)
    values (admin_id, repeat('c', 64), '[]', now()) returning id into batch;
  foreach tag in array array['A','B','C','D','E'] loop
    for day_number in 1..14 loop
      insert into public.word_senses(word_key, sense_key)
        values ('calendar-' || tag || '-' || day_number, 'one') returning id into sense;
      insert into public.word_versions(sense_id, version, import_id, content) values (sense, 1, batch,
        jsonb_build_object('level', 'Calendar fixture ' || tag, 'day', day_number,
          'word', 'word' || day_number, 'translation', 'слово' || day_number));
    end loop;
  end loop;
end $$;

-- (a) Mon/Wed/Fri -> Mon-Fri after Days 1..5 were issued.  (+ (e) rerun)
do $$
declare alice uuid := '00000000-0000-4000-8000-000000000001'; g uuid := gen_random_uuid(); frozen jsonb; got text;
begin
  insert into public.groups(id, name, level, starts_on, teaching_days)
    values (g, 'Calendar A', 'Calendar fixture A', '2099-01-05', '{1,3,5}');
  insert into public.enrollments(group_id, student_id, enrolled_on) values (g, alice, '2099-01-01');
  perform private.issue_assignments(alice, '2099-01-14');
  got := pg_temp.schedule(g);
  if got <> '01-05:1,01-07:2,01-09:3,01-12:4,01-14:5' then raise exception '(a) setup mismatch: %', got; end if;
  frozen := pg_temp.snapshot(g, '2099-01-14');
  update public.groups set teaching_days = '{1,2,3,4,5}' where id = g;
  perform private.issue_assignments(alice, '2099-01-16');
  got := pg_temp.schedule(g);
  if got <> '01-05:1,01-07:2,01-09:3,01-12:4,01-14:5,01-15:6,01-16:7' then
    raise exception '(a) Mon/Wed/Fri -> Mon-Fri back-dated or renumbered work: %', got; end if;
  if pg_temp.snapshot(g, '2099-01-14') <> frozen then raise exception '(a) issued assignments changed'; end if;
  got := pg_temp.counts(g);
  perform private.issue_assignments(alice, '2099-01-16');
  if pg_temp.counts(g) <> got or got <> '7/7' then
    raise exception '(a) repeated run duplicated work: % -> %', got, pg_temp.counts(g); end if;
  update public.enrollments set withdrawn_at = now() where group_id = g;
end $$;

-- (b) starts_on moved earlier after Days 1..3 were issued (enrolled_on before both starts).
do $$
declare alice uuid := '00000000-0000-4000-8000-000000000001'; g uuid := gen_random_uuid(); frozen jsonb; got text;
begin
  insert into public.groups(id, name, level, starts_on, teaching_days)
    values (g, 'Calendar B', 'Calendar fixture B', '2099-01-07', '{1,2,3,4,5}');
  insert into public.enrollments(group_id, student_id, enrolled_on) values (g, alice, '2099-01-01');
  perform private.issue_assignments(alice, '2099-01-09');
  got := pg_temp.schedule(g);
  if got <> '01-07:1,01-08:2,01-09:3' then raise exception '(b) setup mismatch: %', got; end if;
  frozen := pg_temp.snapshot(g, '2099-01-09');
  update public.groups set starts_on = '2099-01-01' where id = g;
  perform private.issue_assignments(alice, '2099-01-12');
  got := pg_temp.schedule(g);
  if got <> '01-07:1,01-08:2,01-09:3,01-12:4' then
    raise exception '(b) earlier start back-dated or renumbered work: %', got; end if;
  if pg_temp.snapshot(g, '2099-01-09') <> frozen then raise exception '(b) issued assignments changed'; end if;
  select string_agg(coalesce(c.study_day::text, '-'), ',' order by c.calendar_date) into got
    from private.group_calendar(g, '2099-01-05', 8) c;
  if got <> '-,-,1,2,3,-,-,4' then raise exception '(b) calendar history mismatch: %', got; end if;
  got := pg_temp.counts(g);
  perform private.issue_assignments(alice, '2099-01-12');
  if pg_temp.counts(g) <> got or got <> '4/4' then
    raise exception '(b) repeated run duplicated work: % -> %', got, pg_temp.counts(g); end if;
  update public.enrollments set withdrawn_at = now() where group_id = g;
end $$;

-- (c) Mon-Fri -> Mon/Wed/Fri after Days 1..5: words keep coming, no ordinal collision.
do $$
declare alice uuid := '00000000-0000-4000-8000-000000000001'; g uuid := gen_random_uuid(); frozen jsonb; got text;
begin
  insert into public.groups(id, name, level, starts_on, teaching_days)
    values (g, 'Calendar C', 'Calendar fixture C', '2099-01-05', '{1,2,3,4,5}');
  insert into public.enrollments(group_id, student_id, enrolled_on) values (g, alice, '2099-01-01');
  perform private.issue_assignments(alice, '2099-01-09');
  got := pg_temp.schedule(g);
  if got <> '01-05:1,01-06:2,01-07:3,01-08:4,01-09:5' then raise exception '(c) setup mismatch: %', got; end if;
  frozen := pg_temp.snapshot(g, '2099-01-09');
  update public.groups set teaching_days = '{1,3,5}' where id = g;
  perform private.issue_assignments(alice, '2099-01-16');
  got := pg_temp.schedule(g);
  if got <> '01-05:1,01-06:2,01-07:3,01-08:4,01-09:5,01-12:6,01-14:7,01-16:8' then
    raise exception '(c) fewer weekdays stalled or collided: %', got; end if;
  if pg_temp.snapshot(g, '2099-01-09') <> frozen then raise exception '(c) issued assignments changed'; end if;
  got := pg_temp.counts(g);
  perform private.issue_assignments(alice, '2099-01-16');
  if pg_temp.counts(g) <> got or got <> '8/8' then
    raise exception '(c) repeated run duplicated work: % -> %', got, pg_temp.counts(g); end if;
  update public.enrollments set withdrawn_at = now() where group_id = g;
end $$;

-- (d) Untouched group: plain ordinals across several runs, never anchored.
do $$
declare alice uuid := '00000000-0000-4000-8000-000000000001'; g uuid := gen_random_uuid(); got text;
begin
  insert into public.groups(id, name, level, starts_on, teaching_days)
    values (g, 'Calendar D', 'Calendar fixture D', '2099-01-05', '{1,3,5}');
  insert into public.enrollments(group_id, student_id, enrolled_on) values (g, alice, '2099-01-01');
  perform private.issue_assignments(alice, '2099-01-09');
  perform private.issue_assignments(alice, '2099-01-16');
  perform private.issue_assignments(alice, '2099-01-16');
  got := pg_temp.schedule(g);
  if got <> '01-05:1,01-07:2,01-09:3,01-12:4,01-14:5,01-16:6' or pg_temp.counts(g) <> '6/6' then
    raise exception '(d) untouched group mismatch: % (%)', got, pg_temp.counts(g); end if;
  if exists (select 1 from public.group_calendar_anchors where group_id = g) then
    raise exception '(d) untouched group was anchored'; end if;
  update public.enrollments set withdrawn_at = now() where group_id = g;
end $$;

-- (d) Nothing issued yet: behaves exactly as before (edits apply from starts_on).
do $$
declare alice uuid := '00000000-0000-4000-8000-000000000001'; g uuid := gen_random_uuid(); got text;
begin
  insert into public.groups(id, name, level, starts_on, teaching_days)
    values (g, 'Calendar E', 'Calendar fixture E', '2099-01-12', '{1,2,3,4,5}');
  insert into public.enrollments(group_id, student_id, enrolled_on) values (g, alice, '2099-01-01');
  update public.groups set teaching_days = '{1,3,5}', starts_on = '2099-01-05' where id = g;
  if exists (select 1 from public.group_calendar_anchors where group_id = g) then
    raise exception '(d) group without issued work was anchored'; end if;
  perform private.issue_assignments(alice, '2099-01-09');
  got := pg_temp.schedule(g);
  if got <> '01-05:1,01-07:2,01-09:3' then raise exception '(d) unissued group mismatch: %', got; end if;
  update public.enrollments set withdrawn_at = now() where group_id = g;
end $$;
rollback;
