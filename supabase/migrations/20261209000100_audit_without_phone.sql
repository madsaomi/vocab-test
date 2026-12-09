-- Audit log minimisation (SPEC §14): the audit trigger copied whole rows, so a phone
-- number set on profiles.contact_phone ended up in audit_logs.subject. Keep only the
-- fact that a phone is set, never the number, and scrub rows already written.

create or replace function private.audit_change() returns trigger
language plpgsql security definer set search_path = ''
as $$
declare
  row_data jsonb;
begin
  if tg_op = 'DELETE' then row_data := to_jsonb(old);
  else row_data := to_jsonb(new);
  end if;
  row_data := row_data - 'display_name' - 'name';
  if row_data ? 'contact_phone' then
    row_data := (row_data - 'contact_phone')
      || jsonb_build_object('contact_phone_set', (row_data->>'contact_phone') is not null);
  end if;
  insert into public.audit_logs(actor_id, source_role, relation_name, operation, subject)
  values (auth.uid(), coalesce(auth.jwt()->>'role', session_user), tg_table_name, tg_op, row_data);
  return null;
end
$$;

revoke all on function private.audit_change() from public;

update public.audit_logs
set subject = (subject - 'contact_phone')
  || jsonb_build_object('contact_phone_set', (subject->>'contact_phone') is not null)
where subject ? 'contact_phone';
