-- Daily Telegram digest worker (SPEC §10).
-- Late closures are reported once: in the digest whose send moment follows them. The window starts where
-- the previous digest's window ended (notification_settings.last_window_end), so a missed day or a changed
-- send time neither drops nor repeats closures; it reaches back at most 7 days. A digest never exceeds Telegram's 4096-character limit: extra lines are
-- summarized. Retryable failures stop after 5 attempts or 24 hours and become permanent, so the manager
-- sees them. A delivery result is accepted only while the row is still claimed by a worker.
alter table public.notifications add column delivery_claimed_at timestamptz;
alter table public.notification_settings add column last_built_on date;
alter table public.notification_settings add column last_window_end timestamptz;

create or replace function public.build_daily_parent_notifications(target_date date default null)
returns integer language plpgsql security definer set search_path = ''
as $$
declare
  report_day date := coalesce(target_date, (now() at time zone 'Asia/Tashkent')::date);
  report_day_start timestamptz := report_day::timestamp at time zone 'Asia/Tashkent';
  fallback_phone text;
  last_end timestamptz;
  send_time time;
  window_end timestamptz;
  window_start timestamptz;
  footer text;
  max_chars constant integer := 4000;
  digest_line text;
  kept integer;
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
  if auth.role() is distinct from 'service_role' and not private.has_role('admin') then raise insufficient_privilege; end if;
  if not isfinite(report_day) then raise invalid_parameter_value; end if;

  select s.default_manager_phone, make_time(s.send_hour, s.send_minute, 0), s.last_window_end
  into fallback_phone, send_time, last_end
  from public.notification_settings s where s.singleton
  for update;
  window_end := (report_day + send_time) at time zone 'Asia/Tashkent';
  -- Continue from the previous digest's window. A rerun for the same or an earlier day (last_end is not
  -- before window_end) uses the plain one-day window; the dedup key keeps reruns idempotent anyway.
  window_start := case
    when last_end is not null and last_end < window_end then greatest(last_end, window_end - interval '7 days')
    else window_end - interval '1 day'
  end;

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
              and a.completed_at >= window_start and a.completed_at < window_end)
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
      footer := E'\nПо вопросам: ' || left(coalesce(manager_phone, fallback_phone, ''), 100);
      body := '';
      kept := 0;
      foreach digest_line in array lines loop
        -- Reserve room for the footer and the "and N more" line.
        exit when char_length(body) + char_length(digest_line) + char_length(footer) + 120 > max_chars;
        body := body || case when kept > 0 then E'\n' else '' end || digest_line;
        kept := kept + 1;
      end loop;
      if kept < array_length(lines, 1) then
        body := body || case when kept > 0 then E'\n' else '' end
          || 'И ещё ' || (array_length(lines, 1) - kept) || ' уведомл. Подробности — у менеджера.';
      end if;
      body := body || footer;
      dedup := 'daily_digest:' || guardian_rec.id::text || ':' || to_char(report_day, 'YYYY-MM-DD');

      insert into public.notifications (guardian_id, report_date, channel, dedup_key, status, message_text)
      values (guardian_rec.id, report_day, 'telegram', dedup, 'pending', body)
      on conflict (dedup_key) do nothing;

      get diagnostics row_inserted = row_count;
      inserted_count := inserted_count + row_inserted;
    end if;
  end loop;

  update public.notification_settings s
  set last_window_end = greatest(coalesce(s.last_window_end, window_end), window_end)
  where s.singleton;

  return inserted_count;
end
$$;

create or replace function public.record_notification_delivery(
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
  if auth.role() is distinct from 'service_role' and not private.has_role('admin') then raise insufficient_privilege; end if;
  if target_notification is null or delivery_status is null
    or delivery_status not in ('sent', 'failed_retryable', 'failed_permanent', 'dry_run') then
    raise invalid_parameter_value;
  end if;

  select n.id, n.attempt_count, n.created_at, n.delivery_claimed_at into notif
  from public.notifications n where n.id = target_notification for update;
  if not found then raise invalid_parameter_value; end if;
  -- A worker whose claim expired was already recorded as delivery_outcome_unknown; its late result
  -- must not put the row back into the queue (it could be sent twice).
  if notif.delivery_claimed_at is null then
    raise object_not_in_prerequisite_state using message = 'notification_not_claimed';
  end if;

  next_num := notif.attempt_count + 1;
  if delivery_status = 'failed_retryable'
    and (next_num >= 5 or notif.created_at < now() - interval '24 hours') then
    delivery_status := 'failed_permanent';
    error_message := coalesce(nullif(btrim(error_message), '') || '; ', '') || 'retry_limit_reached';
  end if;

  insert into public.delivery_attempts (
    notification_id, attempt_number, status, provider_response, error_message
  ) values (
    notif.id, next_num, delivery_status, nullif(btrim(provider_response), ''), nullif(btrim(error_message), '')
  );

  update public.notifications n
  set delivery_claimed_at = null,
      attempt_count = next_num,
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

create function public.claim_due_telegram_notifications()
returns table(notification_id uuid, chat_id bigint, message_text text)
language plpgsql security definer set search_path = ''
as $$
declare
  local_now timestamp := now() at time zone 'Asia/Tashkent';
  report_day date;
begin
  if auth.role() is distinct from 'service_role' then raise insufficient_privilege; end if;

  update public.notification_settings s
  set last_built_on = local_now::date
  where s.singleton
    and s.last_built_on is distinct from local_now::date
    and local_now::time >= make_time(s.send_hour, s.send_minute, 0)
  returning s.last_built_on into report_day;

  if report_day is not null then
    perform public.build_daily_parent_notifications(report_day);
  end if;

  -- An interrupted worker may have reached Telegram. Leave those rows for review.
  with expired as (
    update public.notifications n
    set status = 'failed_permanent', last_error = 'delivery_outcome_unknown',
        delivery_claimed_at = null, next_attempt_at = null, attempt_count = n.attempt_count + 1
    where n.delivery_claimed_at < now() - interval '5 minutes'
    returning n.id, n.attempt_count
  )
  insert into public.delivery_attempts (notification_id, attempt_number, status, error_message)
  select e.id, e.attempt_count, 'failed_permanent', 'delivery_outcome_unknown' from expired e;

  -- Retries stop after 24 hours even if the worker was offline: a stale digest is not sent.
  update public.notifications n
  set status = 'failed_permanent', next_attempt_at = null,
      last_error = coalesce(n.last_error || '; ', '') || 'retry_limit_reached'
  where n.status = 'failed_retryable' and n.delivery_claimed_at is null
    and n.created_at < now() - interval '24 hours';

  return query
  with candidates as (
    select n.id, g.telegram_chat_id
    from public.notifications n
    join public.guardians g on g.id = n.guardian_id
    cross join public.notification_settings s
    where s.singleton and g.telegram_chat_id is not null
      and n.channel = 'telegram' and n.delivery_claimed_at is null
      and (n.status = 'pending' or
        (n.status = 'failed_retryable' and n.next_attempt_at <= now()))
      and (n.report_date + make_time(s.send_hour, s.send_minute, 0)) <= local_now
    order by n.report_date, n.created_at, n.id
    limit 20
    for update of n skip locked
  )
  update public.notifications n
  set delivery_claimed_at = now()
  from candidates c
  where n.id = c.id
  returning n.id, c.telegram_chat_id, n.message_text;
end
$$;

revoke all on function public.claim_due_telegram_notifications() from public, anon, authenticated;
grant execute on function public.claim_due_telegram_notifications(),
  public.record_notification_delivery(uuid,text,text,text) to service_role;

