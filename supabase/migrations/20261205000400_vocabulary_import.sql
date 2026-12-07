create table public.vocabulary_imports (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references public.profiles(id),
  file_hash text not null check (file_hash ~ '^[a-f0-9]{64}$'),
  rows jsonb not null,
  created_at timestamptz not null default now(),
  committed_at timestamptz,
  changed_count integer,
  unique (owner_id, file_hash)
);

create table public.word_senses (
  id uuid primary key default gen_random_uuid(),
  word_key text not null,
  sense_key text not null,
  unique (word_key, sense_key)
);

create table public.word_versions (
  id uuid primary key default gen_random_uuid(),
  sense_id uuid not null references public.word_senses(id),
  version integer not null,
  import_id uuid not null references public.vocabulary_imports(id),
  content jsonb not null,
  created_at timestamptz not null default now(),
  unique (sense_id, version)
);

alter table public.vocabulary_imports enable row level security;
alter table public.word_senses enable row level security;
alter table public.word_versions enable row level security;
revoke all on public.vocabulary_imports, public.word_senses, public.word_versions from anon, authenticated;
grant select on public.vocabulary_imports, public.word_senses, public.word_versions to authenticated;
create policy import_owner_read on public.vocabulary_imports for select to authenticated
  using (owner_id = auth.uid() and private.has_role('admin'));
create policy sense_admin_read on public.word_senses for select to authenticated using (private.has_role('admin'));
create policy version_admin_read on public.word_versions for select to authenticated using (private.has_role('admin'));

create function public.stage_vocabulary(file_hash text, payload jsonb) returns uuid
language plpgsql security definer set search_path = ''
as $$
declare staged_id uuid;
begin
  if not private.has_role('admin') then raise insufficient_privilege; end if;
  if jsonb_typeof(payload) is distinct from 'array' then raise invalid_parameter_value; end if;
  if jsonb_array_length(payload) not between 1 and 1000 or octet_length(payload::text) > 2097152 then
    raise invalid_parameter_value;
  end if;
  if exists (
    select 1 from jsonb_array_elements(payload) r
    where length(coalesce(btrim(r->>'level'), '')) not between 1 and 60
      or length(coalesce(btrim(r->>'unit'), '')) not between 1 and 120
      or length(coalesce(btrim(r->>'word'), '')) not between 1 and 120
      or length(coalesce(btrim(r->>'translation'), '')) not between 1 and 250
      or coalesce(r->>'day', '') !~ '^[1-9][0-9]{0,3}$'
      or length(coalesce(btrim(r->>'word_key'), '')) not between 1 and 120
      or length(coalesce(btrim(r->>'sense_key'), '')) not between 1 and 120
      or coalesce(r->>'image', '') !~ '^(|https://[^[:space:]]+)$'
      or coalesce(r->>'audio', '') !~ '^(|https://[^[:space:]]+)$'
  ) or exists (
    select 1 from jsonb_array_elements(payload) r
    group by r->>'word_key', r->>'sense_key' having count(*) > 1
  ) then raise invalid_parameter_value; end if;

  insert into public.vocabulary_imports (owner_id, file_hash, rows)
  values (auth.uid(), file_hash, payload) on conflict do nothing returning id into staged_id;
  if staged_id is null then
    select v.id into staged_id from public.vocabulary_imports v
    where v.owner_id = auth.uid() and v.file_hash = stage_vocabulary.file_hash;
  end if;
  return staged_id;
end
$$;

create function public.commit_vocabulary(target uuid) returns integer
language plpgsql security definer set search_path = ''
as $$
declare
  batch public.vocabulary_imports%rowtype;
  row_content jsonb;
  stable_id uuid;
  previous public.word_versions%rowtype;
  changed integer := 0;
  conflict_message text;
begin
  if not private.has_role('admin') then raise insufficient_privilege; end if;
  -- Serialize publications, including publications by different administrators.
  perform pg_advisory_xact_lock(743021, 1);
  select * into batch from public.vocabulary_imports
    where id = target and owner_id = auth.uid() for update;
  if not found then raise no_data_found; end if;
  if batch.committed_at is not null then return batch.changed_count; end if;

  for row_content in select value from jsonb_array_elements(batch.rows)
  loop
    row_content := row_content - 'line';
    insert into public.word_senses (word_key, sense_key)
    values (row_content->>'word_key', row_content->>'sense_key') on conflict do nothing;
    select id into stable_id from public.word_senses
      where word_key = row_content->>'word_key' and sense_key = row_content->>'sense_key';
    select * into previous from public.word_versions
      where sense_id = stable_id order by version desc limit 1;
    if previous.content is distinct from row_content then
      insert into public.word_versions (sense_id, version, import_id, content)
      values (stable_id, coalesce(previous.version, 0) + 1, target, row_content);
      changed := changed + 1;
    end if;
  end loop;

  with latest as (
    select distinct on (sense_id) content from public.word_versions order by sense_id, version desc
  )
  select format('Уровень %s, день %s: перевод «%s» подходит нескольким записям.',
    latest.content->>'level', latest.content->>'day', lower(latest.content->>'translation'))
  into conflict_message
  from latest
  group by latest.content->>'level', latest.content->>'day', lower(latest.content->>'translation')
  having count(*) > 1 limit 1;
  if conflict_message is not null then
    raise invalid_parameter_value using message = conflict_message;
  end if;

  update public.vocabulary_imports set committed_at = now(), changed_count = changed where id = target;
  insert into public.audit_logs(actor_id, source_role, relation_name, operation, subject)
  values (auth.uid(), 'authenticated', 'vocabulary_imports', 'COMMIT',
    jsonb_build_object('id', target, 'changed_count', changed));
  return changed;
end
$$;

revoke all on function public.stage_vocabulary(text, jsonb), public.commit_vocabulary(uuid) from public, anon;
grant execute on function public.stage_vocabulary(text, jsonb), public.commit_vocabulary(uuid) to authenticated;
