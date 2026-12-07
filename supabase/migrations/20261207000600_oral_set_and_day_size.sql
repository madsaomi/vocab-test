-- SPEC §9: «Устная проверка: автоматически формировать индивидуальный набор 10–15 слов, сочетая
-- проблемные и случайные хорошо усвоенные. Предложение: примерно половина каждой категории, с
-- заполнением из доступного пула без дубликатов.»
-- Root cause: 20261206000900_oral_checks.sql capped the set at 12 (position check, `limit 12`, the
-- finish_oral_check position regex) with up to 6 words per category. Now the set takes up to 15
-- words: up to 8 weak + 8 established first (cut to 15, so 8/7 or 7/8), then the rest of the
-- pool, de-duplicated by prompt as before. Any pool of 10+ unique prompts gives 10–15 words. The
-- spec does not cover a pool under 10; the check is still generated from every available word.
alter table public.oral_check_items drop constraint oral_check_items_position_check;
alter table public.oral_check_items add constraint oral_check_items_position_check
  check (position between 1 and 15);

create or replace function public.start_oral_check(target_group uuid, target_student uuid) returns uuid
language plpgsql security definer set search_path = ''
as $$
declare
  target uuid;
  selected_versions uuid[];
  selected_categories text[];
begin
  if not private.can_check_student(start_oral_check.target_group, start_oral_check.target_student) then raise insufficient_privilege; end if;
  perform 1 from public.enrollments e
  where e.group_id = start_oral_check.target_group and e.student_id = start_oral_check.target_student and e.withdrawn_at is null
  for update;
  if not found or not private.can_check_student(start_oral_check.target_group, start_oral_check.target_student) then
    raise insufficient_privilege;
  end if;

  select c.id into target from public.oral_checks c
    where c.group_id = start_oral_check.target_group and c.student_id = start_oral_check.target_student and c.finished_at is null;
  if found then return target; end if;

  with assigned_items as materialized (
    select a.id as assignment_id, a.assigned_on, i.position, v.sense_id, v.id as version_id, v.content
    from public.assignments a
    join public.assignment_items i on i.assignment_id = a.id
    join public.word_versions v on v.id = i.word_version_id
    where a.group_id = start_oral_check.target_group and a.student_id = start_oral_check.target_student
      and a.assigned_on <= (now() at time zone 'Asia/Tashkent')::date
  ), latest_assigned as (
    select distinct on (i.sense_id) i.sense_id, i.version_id, i.content
    from assigned_items i
    order by i.sense_id, i.assigned_on desc, i.assignment_id, i.position
  ), written_answers as (
    select i.sense_id, q.answered_at, q.verdict
    from assigned_items i
    join public.assignment_check_questions q on q.assignment_id = i.assignment_id and q.item_position = i.position
    where q.answered_at is not null
    union all
    select i.sense_id, q.answered_at, q.verdict
    from assigned_items i
    join public.assignment_followup_questions q on q.assignment_id = i.assignment_id and q.item_position = i.position
    where q.kind = 'retake' and q.answered_at is not null
  ), latest_verdict as (
    select distinct on (a.sense_id) a.sense_id, a.verdict
    from written_answers a
    order by a.sense_id, a.answered_at desc, a.verdict
  ), categorized as materialized (
    select a.version_id, lower(btrim(a.content->>'translation')) as prompt_key, case
      when s.weak or v.verdict in ('incorrect', 'spelling') then 'weak'
      when s.independent_successes > 0 or s.mastered_at is not null or v.verdict = 'correct' then 'established'
      else 'other'
    end as category, random() as random_weight
    from latest_assigned a
    left join latest_verdict v on v.sense_id = a.sense_id
    left join public.learner_word_state s on s.student_id = start_oral_check.target_student and s.sense_id = a.sense_id
  ), unique_prompts as (
    select distinct on (c.prompt_key) c.version_id, c.category, c.random_weight
    from categorized c
    order by c.prompt_key, case c.category when 'weak' then 0 when 'established' then 1 else 2 end, c.random_weight
  ), ranked as (
    select p.*, row_number() over (partition by p.category order by p.random_weight) as category_rank
    from unique_prompts p
  ), selected as (
    select r.version_id, r.category, r.random_weight
    from ranked r
    order by case
      when r.category in ('weak', 'established') and r.category_rank <= 8 then 0
      when r.category in ('weak', 'established') then 1
      else 2
    end, r.random_weight
    limit 15
  )
  select array_agg(version_id order by random_weight), array_agg(category order by random_weight)
    into selected_versions, selected_categories from selected;
  if selected_versions is null then return null; end if;

  insert into public.oral_checks(group_id, student_id, teacher_id)
    values (start_oral_check.target_group, start_oral_check.target_student, auth.uid()) returning id into target;
  insert into public.oral_check_items(oral_check_id, position, word_version_id, selection)
    select target, i.ordinality, i.version_id, i.category
    from unnest(selected_versions, selected_categories) with ordinality as i(version_id, category, ordinality);
  return target;
end
$$;

create or replace function public.finish_oral_check(target uuid, results jsonb) returns void
language plpgsql security definer set search_path = ''
as $$
declare
  oral public.oral_checks%rowtype;
  total integer;
  received integer;
begin
  select * into oral from public.oral_checks c where c.id = finish_oral_check.target;
  if not found or not private.can_check_student(oral.group_id, oral.student_id) then
    raise insufficient_privilege;
  end if;
  select * into oral from public.oral_checks c where c.id = finish_oral_check.target for update;
  if not found or not private.can_check_student(oral.group_id, oral.student_id) then
    raise insufficient_privilege;
  end if;
  if oral.finished_at is not null then return; end if;

  if jsonb_typeof(finish_oral_check.results) is distinct from 'array' or octet_length(finish_oral_check.results::text) > 32000 then
    raise invalid_parameter_value;
  end if;
  select count(*) into total from public.oral_check_items i where i.oral_check_id = finish_oral_check.target;
  if jsonb_array_length(finish_oral_check.results) <> total or total = 0 or exists (
    select 1 from jsonb_array_elements(finish_oral_check.results) as r(item)
    where jsonb_typeof(r.item) is distinct from 'object'
      or jsonb_typeof(r.item->'position') is distinct from 'number'
      or coalesce(r.item->>'position', '') !~ '^([1-9]|1[0-5])$'
      or coalesce(r.item->>'result', '') not in ('correct', 'incorrect', 'skipped')
      or coalesce(r.item->>'pronunciation', 'not_checked') not in ('clear', 'issue', 'not_checked')
      or coalesce(r.item->>'spelling', 'not_checked') not in ('correct', 'incorrect', 'not_checked')
      or coalesce(jsonb_typeof(r.item->'note'), 'null') not in ('null', 'string')
      or length(r.item->>'note') > 300
  ) then raise invalid_parameter_value; end if;

  select count(distinct i.position) into received
  from jsonb_to_recordset(finish_oral_check.results) as r(position integer)
  join public.oral_check_items i on i.oral_check_id = finish_oral_check.target and i.position = r.position;
  if received <> total then raise invalid_parameter_value; end if;

  update public.oral_check_items i set result = r.result,
    pronunciation = coalesce(r.pronunciation, 'not_checked'), spelling = coalesce(r.spelling, 'not_checked'),
    note = nullif(btrim(r.note), '')
  from jsonb_to_recordset(finish_oral_check.results) as r(position integer, result text, pronunciation text, spelling text, note text)
  where i.oral_check_id = finish_oral_check.target and i.position = r.position;
  update public.oral_checks c set finished_at = now(), finished_by = auth.uid() where c.id = finish_oral_check.target;
end
$$;

-- SPEC §5: «После изучения проверить все 10 слов (или весь фактический набор задания).»
-- Root cause: 20261206000100_assignments.sql issued a day only when the dictionary Day had between
-- 1 and words_per_day words, so a larger Day was skipped silently and no work was issued at all.
-- The dictionary Day is the approved plan (§3: one sequence per level, no automatic redistribution),
-- so the whole Day is issued as the assignment's actual set. A Day with no words still issues nothing.
create or replace function private.issue_assignments(learner uuid, through_day date) returns void
language plpgsql security definer set search_path = ''
as $$
declare g record;
begin
  for g in select gr.id,gr.level,gr.starts_on,min(e.enrolled_on) as first_enrollment
    from public.groups gr join public.enrollments e on e.group_id = gr.id and e.withdrawn_at is null
    where (issue_assignments.learner is null or e.student_id = issue_assignments.learner) and gr.starts_on <= issue_assignments.through_day and e.enrolled_on <= issue_assignments.through_day
    group by gr.id order by gr.id
  loop
    with calendar as materialized (
      select * from private.group_calendar(g.id, greatest(g.starts_on,g.first_enrollment),
        issue_assignments.through_day - greatest(g.starts_on,g.first_enrollment) + 1) where study_day is not null
    ), plans as materialized (
      select c.*, words.ids from calendar c cross join lateral (
        select array_agg(v.id order by v.content->>'word_key',v.content->>'sense_key') as ids
        from (
          select distinct on (sense_id) id,content from public.word_versions
          where created_at < c.deadline_at order by sense_id,version desc
        ) v where v.content->>'level' = g.level and (v.content->>'day')::integer = c.study_day
      ) words where words.ids is not null
    ), issued as (
      insert into public.assignments(student_id,group_id,assigned_on,study_day,deadline_at)
      select e.student_id,g.id,p.calendar_date,p.study_day,p.deadline_at from plans p
      join public.enrollments e on e.group_id = g.id and e.withdrawn_at is null and e.enrolled_on <= p.calendar_date
      join public.profiles s on s.id = e.student_id and s.active
      join public.user_roles r on r.user_id = s.id and r.role = 'student'
      where issue_assignments.learner is null or issue_assignments.learner = e.student_id
      order by e.student_id,p.calendar_date
      on conflict do nothing returning id,assigned_on
    )
    insert into public.assignment_items(assignment_id,position,word_version_id)
    select i.id,u.position,u.version_id from issued i join plans p on p.calendar_date=i.assigned_on
    cross join lateral unnest(p.ids) with ordinality u(version_id,position);
  end loop;
end
$$;

revoke all on function private.issue_assignments(uuid,date) from public, anon, authenticated;
revoke all on function public.start_oral_check(uuid, uuid), public.finish_oral_check(uuid, jsonb)
  from public, anon, authenticated;
grant execute on function public.start_oral_check(uuid, uuid), public.finish_oral_check(uuid, jsonb)
  to authenticated;
