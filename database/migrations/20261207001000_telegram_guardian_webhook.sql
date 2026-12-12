create or replace function public.confirm_telegram_guardian_link(code text, chat_id bigint)
returns jsonb language plpgsql security definer set search_path = ''
as $$
declare
  clean_code text := upper(btrim(coalesce(code, '')));
  link_row record;
  target_guardian uuid;
  linked timestamptz := now();
begin
  if auth.role() is distinct from 'service_role' and not private.has_role('admin') then
    raise insufficient_privilege;
  end if;
  if chat_id is null or chat_id <= 0 or length(clean_code) = 0 then
    raise invalid_parameter_value;
  end if;

  -- Serialize confirmations for the same chat, including the first link.
  perform pg_catalog.pg_advisory_xact_lock(chat_id);

  select gl.id, gl.guardian_id, gl.student_id into link_row
  from public.guardian_links gl
  where gl.link_code = clean_code
    and gl.linked_at is null
    and gl.link_code_expires_at > linked
  for update;
  if not found then raise invalid_parameter_value; end if;

  select g.id into target_guardian from public.guardians g
  where g.telegram_chat_id = chat_id;

  if target_guardian is null then
    target_guardian := link_row.guardian_id;
    update public.guardians g
    set telegram_chat_id = chat_id,
        consent_given_at = coalesce(g.consent_given_at, linked)
    where g.id = target_guardian and g.telegram_chat_id is null;
    -- The code's guardian already belongs to another chat: never move it silently.
    if not found then raise invalid_parameter_value; end if;
  end if;

  if target_guardian <> link_row.guardian_id and exists (
    select 1 from public.guardian_links gl
    where gl.guardian_id = target_guardian and gl.student_id = link_row.student_id
  ) then
    -- This chat's guardian already has a row for the learner (possibly still unconfirmed): confirm that
    -- row and drop the duplicate created with the code.
    update public.guardian_links gl
    set linked_at = coalesce(gl.linked_at, linked), link_code = null, link_code_expires_at = null
    where gl.guardian_id = target_guardian and gl.student_id = link_row.student_id;
    delete from public.guardian_links gl where gl.id = link_row.id;
  else
    update public.guardian_links gl
    set guardian_id = target_guardian,
        linked_at = linked,
        link_code = null,
        link_code_expires_at = null
    where gl.id = link_row.id;
  end if;

  -- The chat already belonged to another guardian record: the placeholder created with the code now has
  -- no links and holds only contact data, so remove it (SPEC §14, data minimization).
  if target_guardian <> link_row.guardian_id then
    delete from public.guardians g
    where g.id = link_row.guardian_id
      and g.telegram_chat_id is null
      and not exists (select 1 from public.guardian_links gl where gl.guardian_id = g.id)
      and not exists (select 1 from public.notifications n where n.guardian_id = g.id);
  end if;

  return jsonb_build_object(
    'guardian_id', target_guardian,
    'student_id', link_row.student_id,
    'linked_at', linked
  );
end
$$;

grant execute on function public.confirm_telegram_guardian_link(text,bigint) to service_role;
