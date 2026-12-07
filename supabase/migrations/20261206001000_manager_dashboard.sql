create function public.manager_dashboard(closed_from date default null, closed_to date default null)
returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
declare
  manager uuid := auth.uid();
  today date := (now() at time zone 'Asia/Tashkent')::date;
  through_day date := coalesce(closed_to, today);
  from_day date := coalesce(closed_from, through_day - 29);
  today_start timestamptz := today::timestamp at time zone 'Asia/Tashkent';
begin
  if not private.has_role('manager') then raise insufficient_privilege; end if;
  if not isfinite(from_day) or not isfinite(through_day) or from_day > through_day then
    raise invalid_parameter_value using message = 'Invalid completion period';
  end if;

  return (
    with direct_students as (
      select ms.student_id from public.manager_students ms where ms.manager_id = manager
    ), managed_enrollments as (
      select e.student_id, e.group_id from public.enrollments e
      join public.groups g on g.id = e.group_id
      where g.manager_id = manager and e.withdrawn_at is null
    ), visible_students as (
      select p.id, p.display_name as name from public.profiles p
      join public.user_roles r on r.user_id = p.id and r.role = 'student'
      where p.active and (
        p.id in (select d.student_id from direct_students d)
        or p.id in (select e.student_id from managed_enrollments e)
      )
    ), scoped_assignments as (
      select a.* from public.assignments a
      join visible_students s on s.id = a.student_id
      where a.assigned_on <= today and (
        a.student_id in (select d.student_id from direct_students d)
        or exists (
          select 1 from managed_enrollments e where e.student_id = a.student_id and e.group_id = a.group_id
        )
      )
    ), report_assignments as (
      select a.id, a.student_id, a.group_id, g.name as group_name, a.assigned_on as date,
        a.study_day, a.deadline_at, a.completed_at,
        case
          when a.completed_at >= a.deadline_at then 'late'
          when a.completed_at is not null then 'completed'
          when a.deadline_at <= now() then 'overdue'
          else 'pending'
        end as status
      from scoped_assignments a join public.groups g on g.id = a.group_id
      where a.completed_at is null
        or (a.completed_at at time zone 'Asia/Tashkent')::date between from_day and through_day
    ), report_scores as (
      select a.*,
        coalesce(latest.correct_count, first_score.correct_count) as correct,
        (select count(*) from public.assignment_items i where i.assignment_id = a.id) as total,
        case when latest.correct_count is not null or c.finished_at is not null then 'graded'
          when c.assignment_id is not null then 'in_progress'
          else 'not_started' end as assessment_state
      from report_assignments a
      left join public.assignment_checks c on c.assignment_id = a.id
      left join lateral (
        select r.correct_count from public.assignment_followup_rounds r
        where r.assignment_id = a.id and r.finished_at is not null
        order by r.round_number desc limit 1
      ) latest on true
      left join lateral (
        select count(*) filter (where q.verdict in ('correct', 'spelling')) as correct_count
        from public.assignment_check_questions q
        where q.assignment_id = a.id
      ) first_score on latest.correct_count is null and c.finished_at is not null
    ), review_debt as (
      select w.student_id, count(*) as overdue
      from public.learner_word_state w join visible_students s on s.id = w.student_id
      where w.next_due_at < today_start and exists (
        select 1 from scoped_assignments a
        join public.assignment_items i on i.assignment_id = a.id
        where a.student_id = w.student_id and i.word_version_id = w.word_version_id
      )
      group by w.student_id
    ), student_totals as (
      select s.id, s.name,
        count(a.id) filter (where a.status = 'overdue') as overdue,
        count(a.id) filter (where a.status = 'pending') as pending,
        count(a.id) filter (where a.status = 'late') as late,
        coalesce(r.overdue, 0) as review_overdue
      from visible_students s left join report_assignments a on a.student_id = s.id
      left join review_debt r on r.student_id = s.id
      group by s.id, s.name, r.overdue
    )
    select jsonb_build_object(
      'today', today,
      'closed_from', from_day,
      'closed_to', through_day,
      'students', coalesce((select jsonb_agg(to_jsonb(s) order by s.name, s.id) from student_totals s), '[]'::jsonb),
      'assignments', coalesce((select jsonb_agg(to_jsonb(a) order by a.date desc, a.group_name, a.id)
        from report_scores a), '[]'::jsonb)
    )
  );
end
$$;

revoke all on function public.manager_dashboard(date, date) from public, anon, authenticated;
grant execute on function public.manager_dashboard(date, date) to authenticated;
