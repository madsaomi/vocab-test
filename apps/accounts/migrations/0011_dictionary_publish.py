from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("student_port", "0010_dictionary_languages")]
    operations = [
        migrations.RunSQL(r"""
        create function private.dictionary_translations(version_id uuid) returns jsonb
        language sql stable set search_path = '' as $$
          select jsonb_object_agg(language_code, jsonb_build_object(
              'prompt', prompt, 'alternatives', alternatives))
          from public.word_version_translations where word_version_id=version_id
        $$;
        revoke all on function private.dictionary_translations(uuid) from public;

        create function public.dictionary_snapshot() returns jsonb
        language plpgsql stable security definer set search_path = '' as $$
        begin
          if not private.has_role('admin') then raise insufficient_privilege; end if;
          return (select coalesce(jsonb_agg(v.content || jsonb_build_object(
            'word_key', s.word_key, 'sense_key', s.sense_key, 'version', v.version,
            'translations', private.dictionary_translations(v.id))
            order by v.content->>'level', (v.content->>'day')::int, v.content->>'word', s.id), '[]')
            from (select distinct on (sense_id) * from public.word_versions
                  order by sense_id, version desc) v
            join public.word_senses s on s.id=v.sense_id);
        end $$;
        revoke all on function public.dictionary_snapshot() from public, anon;
        grant execute on function public.dictionary_snapshot() to authenticated;

        create or replace function private.capture_v1_translation() returns trigger
        language plpgsql security definer set search_path = '' as $$
        begin
          insert into public.word_version_translations(word_version_id, language_code, prompt, alternatives)
          values (new.id, 'ru', new.content->>'translation',
                  array(select jsonb_array_elements_text(new.content->'ru_alternatives')));
          return new;
        end $$;

        create or replace function public.commit_vocabulary(target uuid) returns integer
        language plpgsql security definer set search_path = '' as $$
        declare
          batch public.vocabulary_imports%rowtype;
          previous public.word_versions%rowtype;
          item jsonb;
          payload jsonb;
          prompts jsonb;
          old_prompts jsonb;
          stable_id uuid;
          new_id uuid;
          changed integer := 0;
        begin
          if not private.has_role('admin') then raise insufficient_privilege; end if;
          perform pg_advisory_xact_lock(743021, 1);
          select * into strict batch from public.vocabulary_imports
            where id=target and owner_id=auth.uid() for update;
          if batch.committed_at is not null then return batch.changed_count; end if;

          for item in select value from jsonb_array_elements(batch.rows) loop
            insert into public.word_senses(word_key,sense_key)
              values(item->>'word_key',item->>'sense_key') on conflict do nothing;
            select id into strict stable_id from public.word_senses
              where word_key=item->>'word_key' and sense_key=item->>'sense_key';
            select * into previous from public.word_versions
              where sense_id=stable_id order by version desc limit 1;
            old_prompts := private.dictionary_translations(previous.id);
            payload := item - 'line' - 'version' - 'translations';
            if item ? 'translations' then
              if (item->>'version')::bigint is distinct from previous.version then
                raise invalid_parameter_value using message =
                  'Версия слова изменилась. Скачайте свежую выгрузку и повторите правку.';
              end if;
              prompts := item->'translations';
              if prompts#>>'{ru,prompt}' is distinct from item->>'translation'
                 or nullif(btrim(prompts#>>'{uz,prompt}'),'') is null
                 or nullif(btrim(prompts#>>'{kaa,prompt}'),'') is null then
                raise invalid_parameter_value using message = 'Заполните все три перевода.';
              end if;
              payload := payload || jsonb_build_object('ru_alternatives', prompts#>'{ru,alternatives}');
            else
              -- A legacy upload owns only the v1 fields, including optional CEFR.
              payload := (coalesce(previous.content, '{}') - 'cefr') || payload;
              prompts := jsonb_set(coalesce(old_prompts, '{"ru":{"alternatives":[]}}'),
                                   '{ru,prompt}', item->'translation');
            end if;
            if previous.content is not distinct from payload and old_prompts is not distinct from prompts then
              continue;
            end if;
            insert into public.word_versions(sense_id,version,import_id,content)
              values(stable_id,coalesce(previous.version,0)+1,target,payload) returning id into new_id;
            insert into public.word_version_translations(word_version_id,language_code,prompt,alternatives)
              select new_id, key, value->>'prompt', array(select jsonb_array_elements_text(value->'alternatives'))
              from jsonb_each(prompts) where key in ('uz','kaa');
            changed := changed+1;
          end loop;

          if exists (
            select 1 from (select distinct on (sense_id) content from public.word_versions
                           order by sense_id,version desc) v
            group by content->>'level', content->>'day' having count(*)>100
          ) then raise invalid_parameter_value using message='В одном учебном дне допускается до 100 слов.';
          end if;
          if exists (
            select 1 from (select distinct on (sense_id) id,content from public.word_versions
                           order by sense_id,version desc) v
            join public.word_version_translations t on t.word_version_id=v.id
            group by v.content->>'level', v.content->>'day', t.language_code,
              lower(regexp_replace(translate(case when t.language_code='kaa'
                then translate(t.prompt,'Iİ','ıi') else t.prompt end,'’‘ʻʼ',repeat(chr(39),4)),
                '[[:space:]]+', ' ', 'g'))
            having count(*)>1
          ) then raise invalid_parameter_value using message=
            'В одном уровне и дне повторяется перевод. Уточните значение и повторите загрузку.';
          end if;
          update public.vocabulary_imports set committed_at=now(),changed_count=changed where id=target;
          insert into public.audit_logs(actor_id,source_role,relation_name,operation,subject)
            values(auth.uid(),'authenticated','vocabulary_imports','COMMIT',
                   jsonb_build_object('id',target,'changed_count',changed));
          return changed;
        end $$;
        """)
    ]
