-- Readable plain-text parent digest (DESIGN.md section 9, Telegram).
-- Copied from 20261209000200_audit_open_fixes.sql (Bug 4); only the text building changed:
-- header with the report date, one block per child, no gendered verbs, emoji markers, whole-line
-- truncation with a correct Russian plural, footer with the manager phone(s). Dedup keys, statuses,
-- grants, security definer and search_path are unchanged.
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
  telegram_limit constant integer := 4096;
  footer_reserve integer;
  header_no integer;
  kept_children integer[];
  kept_phones text[];
  footer_line text;
  inserted_count integer := 0;
  guardian_rec record;
  student_rec record;
  assignment_rec record;
  review_debt_count integer;
  lines text[];
  line_is_header boolean[];
  child_first_line integer;
  total_notes integer;
  kept_notes integer;
  dropped integer;
  pos integer;
  entry_cost integer;
  digest_title text;
  contact_line text;
  student_had_lines boolean;
  student_phone text;
  contact_names text[];
  contact_phones text[];
  distinct_phone_count integer;
  idx integer;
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
    line_is_header := array[]::boolean[];
    contact_names := array[]::text[];
    contact_phones := array[]::text[];

    for student_rec in
      select p.id, p.display_name
      from public.guardian_links gl
      join public.profiles p on p.id = gl.student_id
      join public.user_roles r on r.user_id = p.id and r.role = 'student'
      where gl.guardian_id = guardian_rec.id and gl.linked_at is not null and p.active
      order by p.display_name, p.id
    loop
      student_had_lines := false;
      child_first_line := coalesce(array_length(lines, 1), 0) + 1;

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
        student_had_lines := true;
        if assignment_rec.completed_at is null then
          lines := array_append(
            lines,
            '⛔ Задание за ' || to_char(assignment_rec.assigned_on, 'DD.MM.YYYY')
              || ' не выполнено: ' || assignment_rec.correct_count || ' из ' || assignment_rec.total_count
              || case when assignment_rec.total_count % 10 = 1 and assignment_rec.total_count % 100 <> 11
                   then ' слова' else ' слов' end
          );
          line_is_header := array_append(line_is_header, false);
        else
          lines := array_append(
            lines,
            '⏰ Задание за ' || to_char(assignment_rec.assigned_on, 'DD.MM.YYYY') || ' сдано с опозданием'
          );
          line_is_header := array_append(line_is_header, false);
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
        student_had_lines := true;
        lines := array_append(
          lines,
          '🔁 Повторение: ' || review_debt_count
            || case
                 when review_debt_count % 10 = 1 and review_debt_count % 100 <> 11 then ' слово ждёт'
                 when review_debt_count % 10 between 2 and 4 and review_debt_count % 100 not between 12 and 14
                   then ' слова ждут'
                 else ' слов ждут'
               end || ' повторения'
        );
        line_is_header := array_append(line_is_header, false);
      end if;

      if student_had_lines then
        -- The child header goes in front of the lines this child produced.
        lines := lines[1:child_first_line - 1] || ('👤 ' || student_rec.display_name) || lines[child_first_line:];
        line_is_header := line_is_header[1:child_first_line - 1] || true || line_is_header[child_first_line:];

        select nullif(btrim(mp.contact_phone), '') into student_phone
        from (
          select 0 as priority, ms.manager_id as id
          from public.manager_students ms
          where ms.student_id = student_rec.id
          union all
          select 1 as priority, grp.manager_id as id
          from public.enrollments e
          join public.groups grp on grp.id = e.group_id
          where e.student_id = student_rec.id and e.withdrawn_at is null and grp.manager_id is not null
        ) m
        join public.profiles mp on mp.id = m.id
        where nullif(btrim(mp.contact_phone), '') is not null
        order by m.priority, m.id
        limit 1;

        contact_names := array_append(contact_names, student_rec.display_name);
        contact_phones := array_append(contact_phones, left(coalesce(student_phone, fallback_phone, ''), 100));
      end if;
    end loop;

    if coalesce(array_length(lines, 1), 0) > 0 then
      select count(distinct p)::integer into distinct_phone_count
      from unnest(contact_phones) as p;

      if distinct_phone_count <= 1 then
        contact_line := left(coalesce(contact_phones[1], fallback_phone, ''), 100);
        footer := case when contact_line = '' then '' else E'\n\n📞 Вопросы: ' || contact_line end;
      else
        footer := E'\n\n📞 Вопросы:';
        for idx in 1..array_length(contact_names, 1) loop
          if contact_phones[idx] <> '' then
            footer := footer || E'\n' || contact_names[idx] || ' — ' || contact_phones[idx];
          end if;
        end loop;
      end if;

      digest_title := '📚 Stanford Vocabulary · ' || to_char(report_day, 'DD.MM.YYYY');
      select count(*)::integer into total_notes from unnest(line_is_header) h where not h;

      body := digest_title;
      kept_notes := 0;
      kept_children := array[]::integer[];
      header_no := 0;
      -- The full footer may be long (many children, distinct phones): reserve at most 400 characters
      -- for it; the footer actually sent lists only the children kept in the body and is cut at whole lines.
      footer_reserve := least(char_length(footer), 400);
      pos := 1;
      while pos <= array_length(lines, 1) loop
        if line_is_header[pos] then
          header_no := header_no + 1;
          -- A child header is only added together with its first line, never alone.
          entry_cost := 2 + char_length(lines[pos]) + 1 + char_length(lines[pos + 1]);
          -- Reserve room for the footer and the "and N more" line.
          exit when char_length(body) + entry_cost + footer_reserve + 120 > max_chars;
          body := body || E'\n\n' || lines[pos] || E'\n' || lines[pos + 1];
          kept_children := array_append(kept_children, header_no);
          kept_notes := kept_notes + 1;
          pos := pos + 2;
        else
          entry_cost := 1 + char_length(lines[pos]);
          exit when char_length(body) + entry_cost + footer_reserve + 120 > max_chars;
          body := body || E'\n' || lines[pos];
          kept_notes := kept_notes + 1;
          pos := pos + 1;
        end if;
      end loop;
      dropped := total_notes - kept_notes;
      if dropped > 0 then
        body := body || E'\n\nИ ещё ' || dropped
          || case
               when dropped % 10 = 1 and dropped % 100 <> 11 then ' уведомление'
               when dropped % 10 between 2 and 4 and dropped % 100 not between 12 and 14 then ' уведомления'
               else ' уведомлений'
             end || ' — подробности у менеджера';
      end if;
      -- Footer for the children that stayed in the body only, whole lines, never past the Telegram limit.
      kept_phones := array[]::text[];
      for idx in 1..coalesce(array_length(kept_children, 1), 0) loop
        kept_phones := array_append(kept_phones, contact_phones[kept_children[idx]]);
      end loop;
      select count(distinct p)::integer into distinct_phone_count from unnest(kept_phones) as p;
      if distinct_phone_count <= 1 then
        contact_line := left(coalesce(kept_phones[1], fallback_phone, ''), 100);
        footer := case when contact_line = '' then '' else E'\n\n📞 Вопросы: ' || contact_line end;
        if char_length(body) + char_length(footer) > telegram_limit then footer := ''; end if;
      else
        footer := E'\n\n📞 Вопросы:';
        for idx in 1..array_length(kept_children, 1) loop
          if kept_phones[idx] <> '' then
            footer_line := E'\n' || contact_names[kept_children[idx]] || ' — ' || kept_phones[idx];
            exit when char_length(body) + char_length(footer) + char_length(footer_line) > telegram_limit;
            footer := footer || footer_line;
          end if;
        end loop;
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

revoke all on function public.build_daily_parent_notifications(date) from public, anon, authenticated;
grant execute on function public.build_daily_parent_notifications(date) to authenticated;
