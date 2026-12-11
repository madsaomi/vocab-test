begin;
do $$
declare
  alice uuid := '00000000-0000-4000-8000-000000000001';
  bob uuid := '00000000-0000-4000-8000-000000000002';
  manager uuid := '00000000-0000-4000-8000-000000000004';
  admin_id uuid := '00000000-0000-4000-8000-000000000005';
  manager_session uuid := gen_random_uuid();
  admin_session uuid := gen_random_uuid();
  target_group uuid := gen_random_uuid();
  open_overdue uuid := gen_random_uuid();
  closed_late uuid := gen_random_uuid();
  today date := (now() at time zone 'Asia/Tashkent')::date;
  yesterday date := today - 1;
  batch uuid;
  sense uuid;
  version_id uuid;
  code_alice jsonb;
  code_bob jsonb;
  target_guardian uuid;
  built integer;
  notif_id uuid;
  notif_text text;
  attempts_count integer;
  dash jsonb;
begin
  insert into auth.sessions(id, user_id) values (manager_session, manager), (admin_session, admin_id);
  update public.profiles set contact_phone = '+998 90 123 45 67' where id = manager;
  -- SPEC §14: the audit log records that a phone is set, never the number itself.
  if exists (select 1 from public.audit_logs l where l.subject::text like '%90 123 45 67%')
    or not exists (
      select 1 from public.audit_logs l
      where l.relation_name = 'profiles' and l.subject->>'id' = manager::text
        and (l.subject->>'contact_phone_set')::boolean
    ) then
    raise exception 'Audit log stored the phone number or lost the contact_phone_set marker';
  end if;

  insert into public.groups(id, name, level, starts_on, manager_id)
    values (target_group, 'Notifications group', 'Fixture', today - 3, manager);
  insert into public.enrollments(group_id, student_id, enrolled_on)
    values (target_group, alice, today - 3), (target_group, bob, today - 3);

  insert into public.vocabulary_imports(owner_id, file_hash, rows, committed_at)
    values (admin_id, md5(target_group::text) || md5(target_group::text), '[]', now()) returning id into batch;
  insert into public.word_senses(word_key, sense_key) values (target_group || '-1', 'fixture') returning id into sense;
  insert into public.word_versions(sense_id, version, import_id, content)
    values (sense, 1, batch, jsonb_build_object('word', 'notify', 'translation', 'Уведомить', 'unit', 'Unit 1', 'level', 'Fixture', 'day', 1))
    returning id into version_id;

  -- Alice has an open overdue assignment from yesterday with 1 item answered (0/1)
  insert into public.assignments(id, student_id, group_id, assigned_on, study_day, deadline_at, completed_at)
    values (open_overdue, alice, target_group, yesterday, 1, today::timestamp at time zone 'Asia/Tashkent', null);
  insert into public.assignment_items(assignment_id, position, word_version_id) values (open_overdue, 1, version_id);

  -- Bob completed yesterday's assignment late this morning
  insert into public.assignments(id, student_id, group_id, assigned_on, study_day, deadline_at, completed_at)
    values (closed_late, bob, target_group, yesterday, 1,
      today::timestamp at time zone 'Asia/Tashkent',
      (today::timestamp at time zone 'Asia/Tashkent') + interval '1 hour');
  insert into public.assignment_items(assignment_id, position, word_version_id) values (closed_late, 1, version_id);

  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', manager, 'session_id', manager_session, 'role', 'authenticated')::text, true);

  -- Before linking, manager dashboard lists both Alice and Bob under unlinked_students
  dash := public.manager_dashboard(today - 7, today);
  if not exists (
    select 1 from jsonb_array_elements(dash->'unlinked_students') u where u->>'id' = alice::text
  ) or not exists (
    select 1 from jsonb_array_elements(dash->'unlinked_students') u where u->>'id' = bob::text
  ) then
    raise exception 'Expected unlinked students in manager dashboard: %', dash->'unlinked_students';
  end if;

  code_alice := public.create_guardian_link_code(alice, 'Родитель А', '+998 90 111 22 33');

  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', admin_id, 'session_id', admin_session, 'role', 'authenticated')::text, true);

  -- Group chats (negative chat_id) must be rejected
  begin
    perform public.confirm_telegram_guardian_link(code_alice->>'link_code', -100123456);
    raise exception 'Negative group chat_id was accepted';
  exception when invalid_parameter_value then null;
  end;

  perform public.confirm_telegram_guardian_link(code_alice->>'link_code', 987654321);
  target_guardian := (code_alice->>'guardian_id')::uuid;

  -- Link the same guardian to Bob as well to test single consolidated report
  code_bob := public.create_guardian_link_code(bob, 'Родитель Б');
  perform set_config('request.jwt.claims', '{"role":"service_role"}', true);
  if public.confirm_telegram_guardian_link(code_bob->>'link_code', 987654321)->>'guardian_id'
      is distinct from target_guardian::text then
    raise exception 'Expected Telegram chat to reuse the existing guardian';
  end if;
  begin
    perform public.confirm_telegram_guardian_link(code_bob->>'link_code', 987654321);
    raise exception 'Expected a consumed code to be rejected';
  exception when invalid_parameter_value then null;
  end;
  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', admin_id, 'session_id', admin_session, 'role', 'authenticated')::text, true);

  built := public.build_daily_parent_notifications(today);
  if built <> 1 then
    raise exception 'Expected 1 consolidated notification, got %', built;
  end if;

  -- Re-running on the same date must be idempotent
  built := public.build_daily_parent_notifications(today);
  if built <> 0 then
    raise exception 'Expected 0 duplicate notifications on rerun, got %', built;
  end if;

  select n.id, n.message_text into notif_id, notif_text
  from public.notifications n where n.guardian_id = target_guardian and n.report_date = today;

  if notif_text not like '📚 Stanford Vocabulary · ' || to_char(today, 'DD.MM.YYYY') || E'\n\n%'
    or notif_text not like '%👤 %'
    or notif_text not like '%⛔ Задание за ' || to_char(yesterday, 'DD.MM.YYYY') || ' не выполнено: 0 из 1 слова%'
    or notif_text not like '%⏰ Задание за ' || to_char(yesterday, 'DD.MM.YYYY') || ' сдано с опозданием%'
    or notif_text not like '%' || E'\n\n' || '📞 Вопросы: +998 90 123 45 67'
    or char_length(notif_text) > 4096 then
    raise exception 'Consolidated message missing required lines: %', notif_text;
  end if;

  update public.notification_settings set send_hour = 0, send_minute = 0 where singleton;
  perform set_config('request.jwt.claims', '{"role":"service_role"}', true);
  if not exists (
    select 1 from public.claim_due_telegram_notifications() n where n.notification_id = notif_id
  ) then
    raise exception 'Expected the worker to claim this report';
  end if;
  if exists (
    select 1 from public.claim_due_telegram_notifications() n where n.notification_id = notif_id
  ) then
    raise exception 'The worker claimed this report twice';
  end if;

  perform public.record_notification_delivery(notif_id, 'failed_retryable', '429', 'http_429');
  if exists (select 1 from public.claim_due_telegram_notifications() n where n.notification_id = notif_id) then
    raise exception 'Retry was claimed before its scheduled time';
  end if;
  update public.notifications set next_attempt_at = now() where id = notif_id;
  if not exists (select 1 from public.claim_due_telegram_notifications() n where n.notification_id = notif_id) then
    raise exception 'Scheduled retry was not claimed';
  end if;
  perform public.record_notification_delivery(notif_id, 'sent', '{"ok":true}', null);
  if exists (select 1 from public.claim_due_telegram_notifications() n where n.notification_id = notif_id) then
    raise exception 'Sent report was claimed again';
  end if;

  -- A late result from a worker that no longer holds the claim must not change the row.
  begin
    perform public.record_notification_delivery(notif_id, 'failed_retryable', '429', 'http_429');
    raise exception 'Unclaimed delivery result was accepted';
  exception when object_not_in_prerequisite_state then null;
  end;

  select count(*) into attempts_count from public.delivery_attempts d where d.notification_id = notif_id;
  if attempts_count <> 2 then
    raise exception 'Expected 2 delivery attempts, got %', attempts_count;
  end if;

  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', manager, 'session_id', manager_session, 'role', 'authenticated')::text, true);
  dash := public.manager_dashboard(today - 7, today);
  if exists (
    select 1 from jsonb_array_elements(dash->'unlinked_students') u
    where u->>'id' in (alice::text, bob::text)
  ) or jsonb_array_length(dash->'notifications') < 1 then
    raise exception 'Manager dashboard did not reflect linked guardians/notifications: %', dash;
  end if;

  -- Open audit fix 6: manager_dashboard exposes guardian contacts and link status.
  if not exists (
    select 1 from jsonb_array_elements(dash->'guardians') g
    where g->>'student_id' = alice::text
      and g->>'name' = 'Родитель А'
      and g->>'phone' = '+998 90 111 22 33'
      and (g->>'linked')::boolean
      and (g->>'telegram')::boolean
  ) then
    raise exception 'Manager dashboard missing guardian contact details: %', dash->'guardians';
  end if;
end $$;

-- Open audit fixes 4, 5 & 6:
-- (4) Digest lists each child's manager phone when children have different managers; one line when same.
-- (5) Reissuing an unconfirmed code reuses the same guardian row (no duplicate guardians).
-- (6) existing_guardian links a second child; a manager cannot reuse a guardian outside their students.
do $$
declare
  alice uuid := '00000000-0000-4000-8000-000000000001';
  bob uuid := '00000000-0000-4000-8000-000000000002';
  manager1 uuid := '00000000-0000-4000-8000-000000000004';
  manager2 uuid := gen_random_uuid();
  admin_id uuid := '00000000-0000-4000-8000-000000000005';
  m1_session uuid := gen_random_uuid();
  m2_session uuid := gen_random_uuid();
  admin_session uuid := gen_random_uuid();
  grp1 uuid := gen_random_uuid();
  grp2 uuid := gen_random_uuid();
  asgn_a uuid := gen_random_uuid();
  asgn_b uuid := gen_random_uuid();
  batch uuid;
  sense uuid;
  version_id uuid;
  today date := (now() at time zone 'Asia/Tashkent')::date;
  yesterday date := today - 1;
  c1 jsonb;
  c2 jsonb;
  c_second jsonb;
  g_count integer;
  g_id uuid;
  notif_text text;
begin
  -- Create a second manager with a distinct phone number.
  insert into auth.users(id, instance_id, aud, role, email, encrypted_password, email_confirmed_at, created_at, updated_at)
    values (manager2, '00000000-0000-0000-0000-000000000000', 'authenticated', 'authenticated',
      'manager2-audit@example.test', '', now(), now(), now());
  insert into public.profiles(id, display_name, contact_phone, active)
    values (manager2, 'Manager Two', '+998 91 999 88 77', true)
    on conflict (id) do update set display_name = excluded.display_name, contact_phone = excluded.contact_phone, active = true;
  insert into public.user_roles(user_id, role) values (manager2, 'manager') on conflict do nothing;

  insert into auth.sessions(id, user_id) values
    (m1_session, manager1), (m2_session, manager2), (admin_session, admin_id);
  update public.profiles set contact_phone = '+998 90 111 00 01' where id = manager1;

  insert into public.groups(id, name, level, starts_on, manager_id)
    values (grp1, 'Digest G1', 'Fixture', today - 3, manager1),
           (grp2, 'Digest G2', 'Fixture', today - 3, manager2);
  insert into public.enrollments(group_id, student_id, enrolled_on)
    values (grp1, alice, today - 3), (grp2, bob, today - 3);
  insert into public.manager_students(manager_id, student_id)
    values (manager1, alice), (manager2, bob) on conflict do nothing;

  insert into public.vocabulary_imports(owner_id, file_hash, rows, committed_at)
    values (admin_id, md5(grp1::text) || md5(grp2::text), '[]', now()) returning id into batch;
  insert into public.word_senses(word_key, sense_key) values (grp1 || '-1', 'fixture') returning id into sense;
  insert into public.word_versions(sense_id, version, import_id, content)
    values (sense, 1, batch, jsonb_build_object('word', 'phone', 'translation', 'Телефон', 'unit', 'U1', 'level', 'Fixture', 'day', 1))
    returning id into version_id;

  insert into public.assignments(id, student_id, group_id, assigned_on, study_day, deadline_at, completed_at)
    values (asgn_a, alice, grp1, yesterday, 1, today::timestamp at time zone 'Asia/Tashkent', null),
           (asgn_b, bob, grp2, yesterday, 1, today::timestamp at time zone 'Asia/Tashkent', null);
  insert into public.assignment_items(assignment_id, position, word_version_id)
    values (asgn_a, 1, version_id), (asgn_b, 1, version_id);

  -- (5) Two unconfirmed create_guardian_link_code calls for Alice reuse the same guardian row.
  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', manager1, 'session_id', m1_session, 'role', 'authenticated')::text, true);
  c1 := public.create_guardian_link_code(alice, 'Мама', '+998 90 555 00 01');
  c2 := public.create_guardian_link_code(alice, 'Мама Обновл', '+998 90 555 00 02');
  if c1->>'guardian_id' is distinct from c2->>'guardian_id' or c1->>'link_code' = c2->>'link_code' then
    raise exception 'Reissuing unconfirmed code did not reuse guardian or rotate code: % vs %', c1, c2;
  end if;
  select count(*) into g_count from public.guardian_links gl where gl.student_id = alice and gl.linked_at is null;
  if g_count <> 1 then
    raise exception 'Expected 1 unconfirmed link for Alice, got %', g_count;
  end if;

  -- Confirm Alice's link in Telegram.
  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', admin_id, 'session_id', admin_session, 'role', 'authenticated')::text, true);
  perform public.confirm_telegram_guardian_link(c2->>'link_code', 990001234);
  g_id := (c2->>'guardian_id')::uuid;

  -- (6) manager2 (who does not manage Alice) cannot reuse g_id for Bob -> 42501.
  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', manager2, 'session_id', m2_session, 'role', 'authenticated')::text, true);
  begin
    perform public.create_guardian_link_code(bob, '', null, g_id);
    raise exception 'Manager outside guardian scope was allowed to reuse existing_guardian';
  exception when insufficient_privilege then null;
  end;

  -- Admin links Bob to the same guardian via existing_guardian.
  perform set_config('request.jwt.claims',
    jsonb_build_object('sub', admin_id, 'session_id', admin_session, 'role', 'authenticated')::text, true);
  c_second := public.create_guardian_link_code(bob, '', null, g_id);
  if c_second->>'guardian_id' is distinct from g_id::text then
    raise exception 'existing_guardian did not link to same guardian_id: %', c_second;
  end if;
  perform public.confirm_telegram_guardian_link(c_second->>'link_code', 990001234);

  -- (4) Build digest: Alice has manager1 (+998 90 111 00 01), Bob has manager2 (+998 91 999 88 77).
  perform public.build_daily_parent_notifications(today);
  select n.message_text into notif_text from public.notifications n
    where n.guardian_id = g_id and n.report_date = today;
  if notif_text is null
    or position('+998 90 111 00 01' in notif_text) = 0
    or position('+998 91 999 88 77' in notif_text) = 0
    or position(E'📞 Вопросы:\n' in notif_text) = 0
    or position(' — +998 90 111 00 01' in notif_text) = 0
    or position(' — +998 91 999 88 77' in notif_text) = 0
    or position('📞 Вопросы: ' in notif_text) > 0 then
    raise exception 'Digest did not include both manager phones per child: %', notif_text;
  end if;

  -- Same phone for both managers -> single footer line '📞 Вопросы: ...' without the per-child block.
  delete from public.notifications where guardian_id = g_id;
  update public.profiles set contact_phone = '+998 90 111 00 01' where id = manager2;
  perform public.build_daily_parent_notifications(today);
  select n.message_text into notif_text from public.notifications n
    where n.guardian_id = g_id and n.report_date = today;
  if notif_text is null
    or position('📞 Вопросы: +998 90 111 00 01' in notif_text) = 0
    or position(E'📞 Вопросы:\n' in notif_text) > 0
    or position(' — +998' in notif_text) > 0 then
    raise exception 'Digest with shared manager phone did not collapse footer: %', notif_text;
  end if;
end $$;
rollback;
