create function public.my_assignment_study(target uuid) returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare assignment public.assignments%rowtype;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;

  select a.* into assignment
  from public.assignments a
  where a.id = target and a.student_id = auth.uid()
    and a.assigned_on <= (now() at time zone 'Asia/Tashkent')::date
  for share;
  if not found then return null; end if;

  if exists (
    select 1 from public.assignment_checks c
    where c.assignment_id = target and c.finished_at is null
  ) then
    raise object_not_in_prerequisite_state using message = 'Assessment is in progress';
  end if;

  return (
    select jsonb_build_object(
      'id', assignment.id,
      'date', assignment.assigned_on,
      'day', assignment.study_day,
      'group', g.name,
      'words', (
        select coalesce(jsonb_agg(jsonb_build_object(
          'position', i.position,
          'word', v.content->>'word',
          'translation', v.content->>'translation',
          'part_of_speech', v.content->>'part_of_speech',
          'definition', v.content->>'definition',
          'example_1', v.content->>'example_1',
          'example_2', v.content->>'example_2',
          'image', v.content->>'image',
          'audio', v.content->>'audio'
        ) order by i.position), '[]'::jsonb)
        from public.assignment_items i
        join public.word_versions v on v.id = i.word_version_id
        where i.assignment_id = target
      )
    )
    from public.groups g where g.id = assignment.group_id
  );
end
$$;
revoke all on function public.my_assignment_study(uuid) from public, anon;
grant execute on function public.my_assignment_study(uuid) to authenticated;

create or replace function public.my_daily_work() returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare today date := (now() at time zone 'Asia/Tashkent')::date;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;
  perform private.issue_assignments(auth.uid(), today);
  return jsonb_build_object('today', today, 'assignments', coalesce((
    select jsonb_agg(jsonb_build_object(
      'id', a.id,
      'date', a.assigned_on,
      'day', a.study_day,
      'deadline', a.deadline_at,
      'group', g.name,
      'word_count', (select count(*) from public.assignment_items i where i.assignment_id = a.id),
      'assessment_started', c.assignment_id is not null and c.finished_at is null,
      'assessment_finished', c.finished_at is not null
    ) order by a.assigned_on desc, g.name)
    from public.assignments a
    join public.groups g on g.id = a.group_id
    left join public.assignment_checks c on c.assignment_id = a.id
    where a.student_id = auth.uid() and a.completed_at is null and a.assigned_on <= today
  ), '[]'::jsonb));
end
$$;
