alter table public.profiles add column if not exists contact_phone text;

create table public.notification_settings (
  singleton boolean primary key default true check (singleton),
  send_hour smallint not null default 10 check (send_hour between 0 and 23),
  send_minute smallint not null default 0 check (send_minute between 0 and 59),
  default_manager_phone text not null default '+998 00 000 00 00',
  updated_at timestamptz not null default now()
);

insert into public.notification_settings (singleton, send_hour, send_minute, default_manager_phone)
values (true, 10, 0, '+998 00 000 00 00');

create table public.guardians (
  id uuid primary key default gen_random_uuid(),
  display_name text not null check (length(btrim(display_name)) between 1 and 120),
  contact_phone text,
  telegram_chat_id bigint unique check (telegram_chat_id is null or telegram_chat_id > 0),
  consent_given_at timestamptz,
  created_at timestamptz not null default now()
);

create table public.guardian_links (
  id uuid primary key default gen_random_uuid(),
  guardian_id uuid not null references public.guardians(id),
  student_id uuid not null references public.profiles(id),
  link_code text unique,
  link_code_expires_at timestamptz,
  linked_at timestamptz,
  created_at timestamptz not null default now(),
  unique (guardian_id, student_id)
);

create table public.notifications (
  id uuid primary key default gen_random_uuid(),
  guardian_id uuid not null references public.guardians(id),
  report_date date not null,
  channel text not null default 'telegram' check (channel in ('telegram')),
  dedup_key text not null unique,
  status text not null default 'pending'
    check (status in ('pending', 'sent', 'failed_retryable', 'failed_permanent', 'dry_run')),
  message_text text not null,
  attempt_count integer not null default 0 check (attempt_count >= 0),
  last_error text,
  next_attempt_at timestamptz,
  sent_at timestamptz,
  created_at timestamptz not null default now()
);

create index notifications_retry_idx on public.notifications(status, next_attempt_at);
create index notifications_guardian_date_idx on public.notifications(guardian_id, report_date desc);

create table public.delivery_attempts (
  id uuid primary key default gen_random_uuid(),
  notification_id uuid not null references public.notifications(id),
  attempt_number integer not null check (attempt_number >= 1),
  status text not null check (status in ('sent', 'failed_retryable', 'failed_permanent', 'dry_run')),
  provider_response text,
  error_message text,
  attempted_at timestamptz not null default now(),
  unique (notification_id, attempt_number)
);

alter table public.notification_settings enable row level security;
alter table public.guardians enable row level security;
alter table public.guardian_links enable row level security;
alter table public.notifications enable row level security;
alter table public.delivery_attempts enable row level security;

revoke all on public.notification_settings, public.guardians, public.guardian_links,
  public.notifications, public.delivery_attempts from public, anon, authenticated;

create function public.create_guardian_link_code(
  target_student uuid,
  guardian_name text,
  guardian_phone text default null
)
returns jsonb language plpgsql security definer set search_path = ''
as $$
declare
  actor uuid := auth.uid();
  is_admin boolean := private.has_role('admin');
  is_manager boolean := private.has_role('manager');
  clean_name text := btrim(coalesce(guardian_name, ''));
  clean_phone text := nullif(btrim(coalesce(guardian_phone, '')), '');
  new_guardian uuid;
  generated_code text := upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 12));
  expires timestamptz := now() + interval '72 hours';
begin
  if not is_admin and not is_manager then raise insufficient_privilege; end if;
  if target_student is null or length(clean_name) < 1 or length(clean_name) > 120 then
    raise invalid_parameter_value;
  end if;

  if not exists (
    select 1 from public.profiles p
    join public.user_roles r on r.user_id = p.id and r.role = 'student'
    where p.id = target_student and p.active
  ) then
    raise invalid_parameter_value;
  end if;

  if not is_admin then
    if not exists (
      select 1 from public.manager_students ms
      where ms.manager_id = actor and ms.student_id = target_student
    ) and not exists (
      select 1 from public.enrollments e
      join public.groups g on g.id = e.group_id
      where g.manager_id = actor and e.student_id = target_student and e.withdrawn_at is null
    ) then
      raise insufficient_privilege;
    end if;
  end if;

  insert into public.guardians (display_name, contact_phone)
  values (clean_name, clean_phone)
  returning id into new_guardian;

  insert into public.guardian_links (guardian_id, student_id, link_code, link_code_expires_at)
  values (new_guardian, target_student, generated_code, expires);

  return jsonb_build_object(
    'guardian_id', new_guardian,
    'link_code', generated_code,
    'expires_at', expires
  );
end
$$;

create function public.confirm_telegram_guardian_link(code text, chat_id bigint)
returns jsonb language plpgsql security definer set search_path = ''
as $$
declare
  clean_code text := upper(btrim(coalesce(code, '')));
  link_row record;
  linked timestamptz := now();
begin
  if not private.has_role('admin') then raise insufficient_privilege; end if;
  if chat_id is null or chat_id <= 0 or length(clean_code) = 0 then
    raise invalid_parameter_value;
  end if;

  select gl.id, gl.guardian_id, gl.student_id into link_row
  from public.guardian_links gl
  where gl.link_code = clean_code
    and gl.linked_at is null
    and gl.link_code_expires_at > linked;

  if not found then raise invalid_parameter_value; end if;

  update public.guardians g
  set telegram_chat_id = chat_id,
      consent_given_at = coalesce(g.consent_given_at, linked)
  where g.id = link_row.guardian_id;

  update public.guardian_links gl
  set linked_at = linked,
      link_code = null,
      link_code_expires_at = null
  where gl.id = link_row.id;

  return jsonb_build_object(
    'guardian_id', link_row.guardian_id,
    'student_id', link_row.student_id,
    'linked_at', linked
  );
end
$$;

create function public.build_daily_parent_notifications(target_date date default null)
returns integer language plpgsql security definer set search_path = ''
as $$
declare
  report_day date := coalesce(target_date, (now() at time zone 'Asia/Tashkent')::date);
  report_day_start timestamptz := report_day::timestamp at time zone 'Asia/Tashkent';
  fallback_phone text;
  inserted_count integer := 0;
  guardian_rec record;
  student_rec record;
  assignment_rec record;
  review_debt_count integer;
  lines text[];
  manager_phone text;
  body text;
  dedup text;
  row_inserted integer;
begin
  if not private.has_role('admin') then raise insufficient_privilege; end if;
  if not isfinite(report_day) then raise invalid_parameter_value; end if;

  select default_manager_phone into fallback_phone from public.notification_settings where singleton;

  for guardian_rec in
    select g.id, g.telegram_chat_id
    from public.guardians g
    where g.telegram_chat_id is not null and g.telegram_chat_id > 0
      and exists (
        select 1 from public.guardian_links gl
        join public.profiles p on p.id = gl.student_id
        join public.user_roles r on r.user_id = p.id and r.role = 'student'
        where gl.guardian_id = g.id and gl.linked_at is not null and p.active
      )
    order by g.id
  loop
    lines := array[]::text[];
    manager_phone := null;

    for student_rec in
      select p.id, p.display_name
      from public.guardian_links gl
      join public.profiles p on p.id = gl.student_id
      join public.user_roles r on r.user_id = p.id and r.role = 'student'
      where gl.guardian_id = guardian_rec.id and gl.linked_at is not null and p.active
      order by p.display_name, p.id
    loop
      if manager_phone is null then
        select nullif(btrim(mp.contact_phone), '') into manager_phone
        from (
          select ms.manager_id as id from public.manager_students ms where ms.student_id = student_rec.id
          union all
          select grp.manager_id as id from public.enrollments e
          join public.groups grp on grp.id = e.group_id
          where e.student_id = student_rec.id and e.withdrawn_at is null and grp.manager_id is not null
        ) m
        join public.profiles mp on mp.id = m.id
        where nullif(btrim(mp.contact_phone), '') is not null
        limit 1;
      end if;

      for assignment_rec in
        select a.assigned_on, a.deadline_at, a.completed_at,
          coalesce(
            latest.correct_count,
            case when c.finished_at is not null then first_score.correct_count else answered.correct_count end,
            0
          ) as correct_count,
          (select count(*)::integer from public.assignment_items i where i.assignment_id = a.id) as total_count
        from public.assignments a
        left join public.assignment_checks c on c.assignment_id = a.id
        left join lateral (
          select r.correct_count from public.assignment_followup_rounds r
          where r.assignment_id = a.id and r.finished_at is not null
          order by r.round_number desc limit 1
        ) latest on true
        left join lateral (
          select count(*) filter (where q.verdict in ('correct', 'spelling'))::integer as correct_count
          from public.assignment_check_questions q where q.assignment_id = a.id
        ) first_score on true
        left join lateral (
          select count(*) filter (where q.answered_at is not null and q.verdict in ('correct', 'spelling'))::integer as correct_count
          from public.assignment_check_questions q where q.assignment_id = a.id
        ) answered on true
        where a.student_id = student_rec.id
          and a.assigned_on <= report_day
          and (
            (a.completed_at is null and a.deadline_at <= now())
            or (a.completed_at is not null and a.completed_at >= a.deadline_at
              and (a.completed_at at time zone 'Asia/Tashkent')::date = report_day)
          )
        order by a.assigned_on, a.id
      loop
        if assignment_rec.completed_at is null then
          lines := array_append(
            lines,
            'Stanford: ' || student_rec.display_name || ' не завершил задание по Vocabulary за '
              || to_char(assignment_rec.assigned_on, 'DD.MM.YYYY')
              || '. Выполнено: ' || assignment_rec.correct_count || ' из ' || assignment_rec.total_count
              || ' слов. Статус: не закрыто.'
          );
        else
          lines := array_append(
            lines,
            'Stanford: ' || student_rec.display_name || ' завершил задание по Vocabulary за '
              || to_char(assignment_rec.assigned_on, 'DD.MM.YYYY')
              || ' с опозданием. Статус: закрыто.'
          );
        end if;
      end loop;

      select count(*)::integer into review_debt_count
      from public.learner_word_state w
      where w.student_id = student_rec.id
        and w.next_due_at < report_day_start
        and exists (
          select 1 from public.assignments a
          join public.assignment_items i on i.assignment_id = a.id
          where a.student_id = student_rec.id and i.word_version_id = w.word_version_id
        );

      if review_debt_count > 0 then
        lines := array_append(
          lines,
          student_rec.display_name || ': повторение — ' || review_debt_count || ' слов с пропущенным сроком.'
        );
      end if;
    end loop;

    if coalesce(array_length(lines, 1), 0) > 0 then
      body := array_to_string(lines, E'\n') || E'\nПо вопросам: ' || coalesce(manager_phone, fallback_phone);
      dedup := 'daily_digest:' || guardian_rec.id::text || ':' || to_char(report_day, 'YYYY-MM-DD');

      insert into public.notifications (guardian_id, report_date, channel, dedup_key, status, message_text)
      values (guardian_rec.id, report_day, 'telegram', dedup, 'pending', body)
      on conflict (dedup_key) do nothing;

      get diagnostics row_inserted = row_count;
      inserted_count := inserted_count + row_inserted;
    end if;
  end loop;

  return inserted_count;
end
$$;

create function public.record_notification_delivery(
  target_notification uuid,
  delivery_status text,
  provider_response text default null,
  error_message text default null
)
returns void language plpgsql security definer set search_path = ''
as $$
declare
  notif record;
  next_num integer;
begin
  if not private.has_role('admin') then raise insufficient_privilege; end if;
  if target_notification is null or delivery_status is null
    or delivery_status not in ('sent', 'failed_retryable', 'failed_permanent', 'dry_run') then
    raise invalid_parameter_value;
  end if;

  select n.id, n.attempt_count into notif
  from public.notifications n where n.id = target_notification;
  if not found then raise invalid_parameter_value; end if;

  next_num := notif.attempt_count + 1;

  insert into public.delivery_attempts (
    notification_id, attempt_number, status, provider_response, error_message
  ) values (
    notif.id, next_num, delivery_status, nullif(btrim(provider_response), ''), nullif(btrim(error_message), '')
  );

  update public.notifications n
  set attempt_count = next_num,
      status = delivery_status,
      last_error = nullif(btrim(error_message), ''),
      sent_at = case when delivery_status in ('sent', 'dry_run') then coalesce(n.sent_at, now()) else n.sent_at end,
      next_attempt_at = case
        when delivery_status = 'failed_retryable' then now() + (interval '15 minutes' * next_num)
        else null
      end
  where n.id = notif.id;
end
$$;

create or replace function public.manager_dashboard(closed_from date default null, closed_to date default null)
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
    ), unlinked as (
      select s.id, s.name
      from visible_students s
      where not exists (
        select 1 from public.guardian_links gl
        join public.guardians g on g.id = gl.guardian_id
        where gl.student_id = s.id and gl.linked_at is not null and g.telegram_chat_id is not null
      )
    ), visible_notifications as (
      select n.id, g.display_name as guardian_name, g.contact_phone as guardian_phone,
        n.report_date, n.status, n.attempt_count, n.last_error, n.sent_at, n.created_at
      from public.notifications n
      join public.guardians g on g.id = n.guardian_id
      where exists (
        select 1 from public.guardian_links gl
        join visible_students s on s.id = gl.student_id
        where gl.guardian_id = g.id and gl.linked_at is not null
      )
      order by n.report_date desc, n.created_at desc
      limit 30
    )
    select jsonb_build_object(
      'today', today,
      'closed_from', from_day,
      'closed_to', through_day,
      'students', coalesce((select jsonb_agg(to_jsonb(s) order by s.name, s.id) from student_totals s), '[]'::jsonb),
      'assignments', coalesce((select jsonb_agg(to_jsonb(a) order by a.date desc, a.group_name, a.id)
        from report_scores a), '[]'::jsonb),
      'unlinked_students', coalesce((select jsonb_agg(to_jsonb(u) order by u.name, u.id) from unlinked u), '[]'::jsonb),
      'notifications', coalesce((select jsonb_agg(to_jsonb(n)) from visible_notifications n), '[]'::jsonb)
    )
  );
end
$$;

revoke all on function public.create_guardian_link_code(uuid,text,text),
  public.confirm_telegram_guardian_link(text,bigint),
  public.build_daily_parent_notifications(date),
  public.record_notification_delivery(uuid,text,text,text) from public, anon, authenticated;
grant execute on function public.create_guardian_link_code(uuid,text,text),
  public.confirm_telegram_guardian_link(text,bigint),
  public.build_daily_parent_notifications(date),
  public.record_notification_delivery(uuid,text,text,text) to authenticated;
