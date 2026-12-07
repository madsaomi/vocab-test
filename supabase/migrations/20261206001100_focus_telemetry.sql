create table public.focus_events (
  id uuid primary key default gen_random_uuid(),
  student_id uuid not null references public.profiles(id),
  session_kind text not null check (session_kind in ('check', 'followup', 'review')),
  session_id uuid not null,
  round_number integer not null default 0 check (round_number >= 0),
  question integer not null check (question >= 0),
  phase text not null check (phase in ('question', 'pronunciation', 'correction_question', 'feedback')),
  signal text not null check (signal in ('visibility_hidden', 'window_blur', 'pagehide', 'paste_attempt', 'active_tick')),
  started_at timestamptz not null,
  ended_at timestamptz not null,
  duration_ms integer not null check (duration_ms >= 0 and duration_ms <= 86400000),
  client_event_id text not null,
  created_at timestamptz not null default now(),
  check (ended_at >= started_at),
  unique (student_id, session_kind, session_id, client_event_id)
);

create index focus_events_student_started_idx on public.focus_events(student_id, started_at);
create index focus_events_session_idx on public.focus_events(session_kind, session_id, started_at);

alter table public.focus_events enable row level security;

create table public.focus_settings (
  singleton boolean primary key default true check (singleton),
  interruption_threshold integer not null default 3 check (interruption_threshold between 1 and 100),
  updated_at timestamptz not null default now()
);

insert into public.focus_settings (singleton, interruption_threshold) values (true, 3);

alter table public.focus_settings enable row level security;

create function public.record_focus_event(
  session_kind text,
  session_id uuid,
  round_number integer,
  question integer,
  phase text,
  signal text,
  started_at timestamptz,
  ended_at timestamptz,
  duration_ms integer,
  client_event_id text
)
returns void language plpgsql security definer set search_path = ''
as $$
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;

  if session_kind is null or session_kind not in ('check', 'followup', 'review')
    or session_id is null
    or round_number is null or round_number < 0
    or question is null or question < 0
    or phase is null or phase not in ('question', 'pronunciation', 'correction_question', 'feedback')
    or signal is null or signal not in ('visibility_hidden', 'window_blur', 'pagehide', 'paste_attempt', 'active_tick')
    or started_at is null or ended_at is null or not isfinite(started_at) or not isfinite(ended_at) or ended_at < started_at
    or duration_ms is null or duration_ms < 0 or duration_ms > 86400000
    or client_event_id is null or length(trim(client_event_id)) < 1 or length(trim(client_event_id)) > 120 then
    raise invalid_parameter_value;
  end if;

  if session_kind in ('check', 'followup') then
    if not exists (
      select 1 from public.assignments a where a.id = session_id and a.student_id = auth.uid()
    ) then raise insufficient_privilege; end if;
  elsif session_kind = 'review' then
    if not exists (
      select 1 from public.review_sessions s where s.id = session_id and s.student_id = auth.uid()
    ) then raise insufficient_privilege; end if;
  else
    raise insufficient_privilege;
  end if;

  insert into public.focus_events (
    student_id, session_kind, session_id, round_number, question, phase, signal,
    started_at, ended_at, duration_ms, client_event_id
  ) values (
    auth.uid(), session_kind, session_id, round_number, question, phase, signal,
    started_at, ended_at, duration_ms, trim(client_event_id)
  )
  on conflict (student_id, session_kind, session_id, client_event_id) do nothing;
end
$$;

create function private.teacher_report_focus_events(target uuid, learner uuid, from_day date, to_day date)
returns table (
  id uuid, student_id uuid, session_kind text, session_id uuid, question integer, phase text,
  signal text, started_at timestamptz, duration_ms integer
)
language sql stable set search_path = ''
as $$
  select e.id, e.student_id, e.session_kind, e.session_id, e.question, e.phase,
    e.signal, e.started_at, e.duration_ms
  from private.report_group_students(target) p
  join public.focus_events e on e.student_id = p.id
  where (learner is null or p.id = learner)
    and e.started_at >= from_day::timestamp at time zone 'Asia/Tashkent'
    and e.started_at < (to_day + 1)::timestamp at time zone 'Asia/Tashkent'
    and (
      (e.session_kind in ('check', 'followup') and exists (
        select 1 from public.assignments a
        where a.id = e.session_id and a.group_id = target and a.student_id = p.id
      ))
      or e.session_kind = 'review'
    )
$$;

create or replace function public.teacher_group_report(target uuid, from_day date, to_day date, learner uuid default null,
  unit_name text default null, assignment_status text default null)
returns jsonb language plpgsql stable security definer set search_path = ''
as $$
declare
  students jsonb;
  roster jsonb;
  units jsonb;
  group_data jsonb;
  threshold integer;
begin
  perform private.require_teacher_report(target, learner, from_day, to_day, assignment_status);
  select interruption_threshold into threshold from public.focus_settings where singleton;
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
  ), focus as (
    select f.student_id,
      coalesce(round(sum(f.duration_ms) filter (where f.signal = 'active_tick') / 1000.0)::integer, 0) as active_seconds,
      coalesce(round(sum(f.duration_ms) filter (where f.signal in ('visibility_hidden', 'window_blur', 'pagehide')) / 1000.0)::integer, 0) as away_seconds,
      count(*) filter (where f.signal in ('visibility_hidden', 'window_blur', 'pagehide'))::integer as interruptions,
      count(*) filter (where f.signal = 'paste_attempt')::integer as paste_attempts
    from private.teacher_report_focus_events(target,learner,from_day,to_day) f
    group by f.student_id
  )
  select coalesce(jsonb_agg(jsonb_build_object('id',p.id,'name',p.name,
    'assigned',coalesce(a.assigned,0),'due',coalesce(a.due,0),'completed',coalesce(a.completed,0),
    'completed_due',coalesce(a.completed_due,0),'overdue',coalesce(a.overdue,0),'late',coalesce(a.late,0),
    'first_correct',coalesce(a.first_correct,0),'first_total',coalesce(a.first_total,0),
    'final_correct',coalesce(a.final_correct,0),'final_total',coalesce(a.final_total,0),
    'review_correct',coalesce(o.review_correct,0),'review_total',coalesce(o.review_total,0),
    'spelling_errors',coalesce(o.spelling_errors,0),'pronunciation_issues',coalesce(o.pronunciation_issues,0),
    'pronunciation_unavailable',coalesce(o.pronunciation_unavailable,0),
    'active_seconds',coalesce(f.active_seconds,0),'away_seconds',coalesce(f.away_seconds,0),
    'interruptions',coalesce(f.interruptions,0),'paste_attempts',coalesce(f.paste_attempts,0),
    'suggest_oral_check',coalesce(f.interruptions,0) >= coalesce(threshold, 3)) order by p.name), '[]'::jsonb)
  into students from private.report_group_students(target) p
  left join assignments a on a.student_id = p.id
  left join outcomes o on o.student_id = p.id
  left join focus f on f.student_id = p.id
  where learner is null or p.id = learner;

  return jsonb_build_object('group',group_data,'from_day',from_day,'to_day',to_day,
    'units',units,'roster',roster,'students',students);
end
$$;

create or replace function public.teacher_student_report(target uuid, learner uuid, from_day date, to_day date,
  unit_name text default null, assignment_status text default null)
returns jsonb language plpgsql stable security definer set search_path = ''
as $$
declare
  assignments jsonb;
  problems jsonb;
  future jsonb;
  history jsonb;
  focus_summary jsonb;
  focus_list jsonb;
  threshold integer;
begin
  if learner is null then raise insufficient_privilege; end if;
  perform private.require_teacher_report(target,learner,from_day,to_day,assignment_status);
  select interruption_threshold into threshold from public.focus_settings where singleton;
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

  select jsonb_build_object(
    'active_seconds', coalesce(round(sum(f.duration_ms) filter (where f.signal = 'active_tick') / 1000.0)::integer, 0),
    'away_seconds', coalesce(round(sum(f.duration_ms) filter (where f.signal in ('visibility_hidden', 'window_blur', 'pagehide')) / 1000.0)::integer, 0),
    'interruptions', count(*) filter (where f.signal in ('visibility_hidden', 'window_blur', 'pagehide'))::integer,
    'paste_attempts', count(*) filter (where f.signal = 'paste_attempt')::integer,
    'suggest_oral_check', count(*) filter (where f.signal in ('visibility_hidden', 'window_blur', 'pagehide')) >= coalesce(threshold, 3)
  )
  into focus_summary
  from private.teacher_report_focus_events(target,learner,from_day,to_day) f;

  select coalesce(jsonb_agg(to_jsonb(e) order by e.started_at desc, e.id), '[]'::jsonb)
  into focus_list from (
    select f.id, f.started_at, f.duration_ms, f.signal, f.session_kind, f.question, f.phase
    from private.teacher_report_focus_events(target,learner,from_day,to_day) f
    where f.signal <> 'active_tick'
    order by f.started_at desc, f.id limit 50
  ) e;

  return jsonb_build_object('group',(select jsonb_build_object('id',g.id,'name',g.name) from public.groups g where g.id=target),
    'student',(select to_jsonb(p) from private.report_group_students(target) p where p.id=learner),
    'assignments',assignments,'problem_words',problems,'future_reviews',future,'attempts',history,
    'focus_summary',focus_summary,'focus_events',focus_list);
end
$$;

revoke all on function private.teacher_report_focus_events(uuid,uuid,date,date) from public, anon, authenticated;
revoke all on function public.record_focus_event(text,uuid,integer,integer,text,text,timestamptz,timestamptz,integer,text)
  from public, anon, authenticated;
grant execute on function public.record_focus_event(text,uuid,integer,integer,text,text,timestamptz,timestamptz,integer,text)
  to authenticated;
