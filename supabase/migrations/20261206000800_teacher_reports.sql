create index review_history_student_checked_idx on public.review_history(student_id, checked_at);

create function private.report_group_students(target uuid)
returns table (id uuid, name text)
language sql stable set search_path = ''
as $$
  select p.id, p.display_name
  from public.enrollments e
  join public.profiles p on p.id = e.student_id
  join public.user_roles r on r.user_id = p.id and r.role = 'student'
  where e.group_id = target and e.withdrawn_at is null and p.active
$$;

create function private.require_teacher_report(target uuid, learner uuid, from_day date, to_day date, assignment_status text)
returns void language plpgsql stable set search_path = ''
as $$
begin
  if not private.teaches(target) or (
    learner is not null and not exists (select 1 from private.report_group_students(target) p where p.id = learner)
  ) then raise insufficient_privilege; end if;
  if from_day is null or to_day is null or not isfinite(from_day) or not isfinite(to_day)
    or from_day > to_day or (assignment_status is not null and assignment_status not in ('open','overdue','completed')) then
    raise invalid_parameter_value;
  end if;
end
$$;

create function private.teacher_report_assignments(target uuid, learner uuid, from_day date, to_day date,
  unit_name text, assignment_status text)
returns table (
  id uuid, student_id uuid, date date, study_day integer, deadline_at timestamptz,
  completed_at timestamptz, status text, first_correct integer, first_total integer,
  final_correct integer, final_total integer, attempts integer
)
language sql stable set search_path = ''
as $$
  with scoped as (
    select a.*, case
      when a.completed_at is not null then 'completed'
      when a.deadline_at <= now() then 'overdue'
      else 'open'
    end as state
    from public.assignments a join private.report_group_students(target) p on p.id = a.student_id
    where a.group_id = target and a.assigned_on between from_day and to_day
      and (learner is null or p.id = learner)
  )
  select a.id, a.student_id, a.assigned_on, a.study_day, a.deadline_at, a.completed_at, a.state,
    first_score.correct, first_score.total, final_score.correct, final_score.total,
    (c.assignment_id is not null)::integer + retakes.attempts
  from scoped a
  left join public.assignment_checks c on c.assignment_id = a.id
  cross join lateral (
    select count(*) filter (where r.phase in ('retake', 'finished'))::integer as attempts,
      coalesce(max(r.round_number) filter (where r.phase = 'finished'), 0) as last_completed
    from public.assignment_followup_rounds r where r.assignment_id = a.id
  ) retakes
  cross join lateral (
    select count(*) filter (where q.verdict in ('correct','spelling'))::integer as correct,
      count(*)::integer as total
    from private.assignment_independent_answers(a.id, 0) q
    join public.assignment_items i on i.assignment_id = a.id and i.position = q.item_position
    join public.word_versions v on v.id = i.word_version_id
    where (c.finished_at is not null or q.question <= c.current_question)
      and (unit_name is null or v.content->>'unit' = unit_name)
  ) first_score
  cross join lateral (
    select count(*) filter (where q.verdict in ('correct','spelling'))::integer as correct,
      count(*)::integer as total
    from private.assignment_independent_answers(a.id, retakes.last_completed) q
    join public.assignment_items i on i.assignment_id = a.id and i.position = q.item_position
    join public.word_versions v on v.id = i.word_version_id
    where c.finished_at is not null and (unit_name is null or v.content->>'unit' = unit_name)
  ) final_score
  where (assignment_status is null or a.state = assignment_status) and (
    unit_name is null or exists (
      select 1 from public.assignment_items i join public.word_versions v on v.id = i.word_version_id
      where i.assignment_id = a.id and v.content->>'unit' = unit_name
    )
  )
$$;

-- Reviews are learner-level. Report them only for senses this group previously assigned.
create function private.teacher_report_outcomes(target uuid, learner uuid, from_day date, to_day date, unit_name text)
returns table (
  student_id uuid, sense_id uuid, version_id uuid, source text, event_key text, checked_at timestamptz,
  verdict text, pronunciation_status text, content jsonb
)
language sql stable set search_path = ''
as $$
  select h.student_id, h.sense_id, h.word_version_id, h.source_kind, h.source_key, h.checked_at,
    h.verdict, h.pronunciation_status, v.content
  from private.report_group_students(target) p
  join public.review_history h on h.student_id = p.id
  join public.word_versions v on v.id = h.word_version_id
  where (learner is null or p.id = learner)
    and h.checked_at >= from_day::timestamp at time zone 'Asia/Tashkent'
    and h.checked_at < (to_day + 1)::timestamp at time zone 'Asia/Tashkent'
    and (unit_name is null or v.content->>'unit' = unit_name)
    and (
      (h.source_kind in ('initial','retake') and exists (
        select 1 from public.assignments a where a.group_id = target and a.student_id = p.id
          and a.id::text = split_part(h.source_key, ':', 1)
      )) or (h.source_kind = 'review' and exists (
        select 1 from public.assignments a
        join public.assignment_items i on i.assignment_id = a.id
        join public.word_versions earlier on earlier.id = i.word_version_id
        where a.group_id = target and a.student_id = p.id and earlier.sense_id = h.sense_id
          and a.assigned_on <= (h.checked_at at time zone 'Asia/Tashkent')::date
      ))
    )
$$;

create function public.list_teacher_groups() returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
begin
  if not private.has_role('teacher') then raise insufficient_privilege; end if;
  return (
    select coalesce(jsonb_agg(jsonb_build_object('id',g.id,'name',g.name,'level',g.level,'starts_on',g.starts_on)
      order by g.starts_on,g.name), '[]'::jsonb)
    from public.groups g join public.teacher_groups t on t.group_id = g.id where t.teacher_id = auth.uid()
  );
end
$$;

create function public.teacher_group_report(target uuid, from_day date, to_day date, learner uuid default null,
  unit_name text default null, assignment_status text default null)
returns jsonb language plpgsql stable security definer set search_path = ''
as $$
declare
  students jsonb;
  roster jsonb;
  units jsonb;
  group_data jsonb;
begin
  perform private.require_teacher_report(target, learner, from_day, to_day, assignment_status);
  select jsonb_build_object('id', g.id, 'name', g.name, 'level', g.level)
    into group_data from public.groups g where g.id = target;
  select coalesce(jsonb_agg(to_jsonb(p) order by p.name), '[]'::jsonb) into roster
    from private.report_group_students(target) p;
  select coalesce(jsonb_agg(u.unit order by u.unit), '[]'::jsonb) into units
  from (
    select distinct v.content->>'unit' as unit from public.assignments a
    join private.report_group_students(target) p on p.id = a.student_id
    join public.assignment_items i on i.assignment_id = a.id
    join public.word_versions v on v.id = i.word_version_id
    where a.group_id = target and nullif(v.content->>'unit', '') is not null
  ) u;

  with assignments as (
    select a.student_id, count(*) as assigned, count(*) filter (where a.deadline_at <= now()) as due,
      count(*) filter (where a.completed_at is not null) as completed,
      count(*) filter (where a.completed_at is not null and a.deadline_at <= now()) as completed_due,
      count(*) filter (where a.status = 'overdue') as overdue,
      count(*) filter (where a.completed_at >= a.deadline_at) as late,
      sum(a.first_correct) as first_correct, sum(a.first_total) as first_total,
      sum(a.final_correct) as final_correct, sum(a.final_total) as final_total
    from private.teacher_report_assignments(target,learner,from_day,to_day,unit_name,assignment_status) a
    group by a.student_id
  ), outcomes as (
    select o.student_id, count(*) filter (where o.source = 'review' and o.verdict in ('correct','spelling')) as review_correct,
      count(*) filter (where o.source = 'review') as review_total,
      count(*) filter (where o.verdict = 'spelling') as spelling_errors,
      count(*) filter (where o.pronunciation_status = 'issue') as pronunciation_issues,
      count(*) filter (where o.pronunciation_status = 'unavailable') as pronunciation_unavailable
    from private.teacher_report_outcomes(target,learner,from_day,to_day,unit_name) o
    group by o.student_id
  )
  select coalesce(jsonb_agg(jsonb_build_object('id',p.id,'name',p.name,
    'assigned',coalesce(a.assigned,0),'due',coalesce(a.due,0),'completed',coalesce(a.completed,0),
    'completed_due',coalesce(a.completed_due,0),'overdue',coalesce(a.overdue,0),'late',coalesce(a.late,0),
    'first_correct',coalesce(a.first_correct,0),'first_total',coalesce(a.first_total,0),
    'final_correct',coalesce(a.final_correct,0),'final_total',coalesce(a.final_total,0),
    'review_correct',coalesce(o.review_correct,0),'review_total',coalesce(o.review_total,0),
    'spelling_errors',coalesce(o.spelling_errors,0),'pronunciation_issues',coalesce(o.pronunciation_issues,0),
    'pronunciation_unavailable',coalesce(o.pronunciation_unavailable,0)) order by p.name), '[]'::jsonb)
  into students from private.report_group_students(target) p
  left join assignments a on a.student_id = p.id
  left join outcomes o on o.student_id = p.id
  where learner is null or p.id = learner;

  return jsonb_build_object('group',group_data,'from_day',from_day,'to_day',to_day,
    'units',units,'roster',roster,'students',students);
end
$$;

create function public.teacher_student_report(target uuid, learner uuid, from_day date, to_day date,
  unit_name text default null, assignment_status text default null)
returns jsonb language plpgsql stable security definer set search_path = ''
as $$
declare
  assignments jsonb;
  problems jsonb;
  future jsonb;
  history jsonb;
begin
  if learner is null then raise insufficient_privilege; end if;
  perform private.require_teacher_report(target,learner,from_day,to_day,assignment_status);
  select coalesce(jsonb_agg(to_jsonb(a) - 'student_id' order by a.date desc,a.id), '[]'::jsonb) into assignments
    from private.teacher_report_assignments(target,learner,from_day,to_day,unit_name,assignment_status) a;

  with outcomes as materialized (
    select o.* from private.teacher_report_outcomes(target,learner,from_day,to_day,unit_name) o
  ), problem_counts as (
    select o.sense_id, count(*) filter (where o.verdict = 'incorrect') as incorrect,
      count(*) filter (where o.verdict = 'spelling') as spelling,
      count(*) filter (where o.pronunciation_status = 'issue') as pronunciation_issues
    from outcomes o group by o.sense_id
    having bool_or(o.verdict in ('incorrect','spelling') or o.pronunciation_status = 'issue')
  ), latest as (
    select distinct on (o.sense_id) o.sense_id,o.content
    from outcomes o order by o.sense_id,o.checked_at desc,o.event_key
  )
  select coalesce(jsonb_agg(to_jsonb(p) || jsonb_build_object(
    'word', l.content->>'word', 'translation', l.content->>'translation')
    order by p.incorrect desc,p.spelling desc,p.pronunciation_issues desc,l.content->>'word'), '[]'::jsonb)
  into problems from problem_counts p join latest l using (sense_id);

  select coalesce(jsonb_agg(to_jsonb(w) order by w.due_at,w.word), '[]'::jsonb)
  into future from (
    select v.content->>'word' as word, v.content->>'translation' as translation, s.next_due_at as due_at
    from public.learner_word_state s join public.word_versions v on v.id = s.word_version_id
    where s.student_id = learner and s.next_due_at > now()
      and (unit_name is null or v.content->>'unit' = unit_name)
      and exists (
        select 1 from public.assignments a
        join public.assignment_items i on i.assignment_id = a.id
        join public.word_versions earlier on earlier.id = i.word_version_id
        where a.group_id = target and a.student_id = learner and earlier.sense_id = s.sense_id
      )
    order by s.next_due_at,v.content->>'word' limit 50
  ) w;

  select coalesce(jsonb_agg(to_jsonb(h) order by h.date desc,h.id), '[]'::jsonb)
  into history from (
    select o.source || ':' || o.event_key as id, o.checked_at as date, o.source,
      o.content->>'word' as word, o.content->>'translation' as translation, o.verdict, o.pronunciation_status,
      coalesce(first_answer.raw_answer,retake.raw_answer,review.raw_answer) as answer
    from private.teacher_report_outcomes(target,learner,from_day,to_day,unit_name) o
    left join public.assignment_check_questions first_answer on o.source = 'initial'
      and first_answer.assignment_id::text = split_part(o.event_key,':',1)
      and first_answer.question::text = split_part(o.event_key,':',2)
    left join public.assignment_followup_questions retake on o.source = 'retake' and retake.kind = 'retake'
      and retake.assignment_id::text = split_part(o.event_key,':',1)
      and retake.round_number::text = split_part(o.event_key,':',2)
      and retake.question::text = split_part(o.event_key,':',3)
    left join public.review_session_questions review on o.source = 'review'
      and review.session_id::text = split_part(o.event_key,'/',1)
      and review.question::text = split_part(o.event_key,'/',2)
    order by o.checked_at desc,id limit 100
  ) h;

  return jsonb_build_object('group',(select jsonb_build_object('id',g.id,'name',g.name) from public.groups g where g.id=target),
    'student',(select to_jsonb(p) from private.report_group_students(target) p where p.id=learner),
    'assignments',assignments,'problem_words',problems,'future_reviews',future,'attempts',history);
end
$$;

revoke all on function private.report_group_students(uuid), private.require_teacher_report(uuid,uuid,date,date,text),
  private.teacher_report_assignments(uuid,uuid,date,date,text,text), private.teacher_report_outcomes(uuid,uuid,date,date,text)
  from public, anon, authenticated;
revoke all on function public.list_teacher_groups(), public.teacher_group_report(uuid,date,date,uuid,text,text),
  public.teacher_student_report(uuid,uuid,date,date,text,text) from public, anon, authenticated;
grant execute on function public.list_teacher_groups(), public.teacher_group_report(uuid,date,date,uuid,text,text),
  public.teacher_student_report(uuid,uuid,date,date,text,text) to authenticated;
