from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("student_port", "0009_manage_students")]
    # Additive rollout. Rolling the application back to v1 must retain translations.
    operations = [
        migrations.RunSQL("""
            alter table public.groups add column prompt_language text not null default 'ru'
                check (prompt_language in ('ru', 'uz', 'kaa'));
            alter table public.profiles add column prompt_language text
                check (prompt_language in ('ru', 'uz', 'kaa'));
            update public.profiles p set prompt_language = 'ru'
            where exists (select from public.user_roles r where r.user_id=p.id and r.role='student');

            create table public.word_version_translations (
                word_version_id uuid not null references public.word_versions(id),
                language_code text not null check (language_code in ('ru', 'uz', 'kaa')),
                prompt text not null check (length(btrim(prompt)) > 0 and length(prompt) <= 250),
                alternatives text[] not null default '{}',
                primary key (word_version_id, language_code)
            );
            alter table public.word_version_translations enable row level security;
            revoke all on public.word_version_translations from public, anon, authenticated, service_role;

            -- Only the existing Russian prompt is known. Legacy alternatives are English.
            insert into public.word_version_translations(word_version_id, language_code, prompt)
            select id, 'ru', content->>'translation' from public.word_versions
            on conflict (word_version_id, language_code) do nothing;

            create function private.capture_v1_translation() returns trigger
            language plpgsql security definer set search_path = '' as $$
            begin
                insert into public.word_version_translations(word_version_id, language_code, prompt)
                values (new.id, 'ru', new.content->>'translation');
                return new;
            end $$;
            revoke all on function private.capture_v1_translation() from public;
            create trigger capture_v1_translation after insert on public.word_versions
                for each row execute function private.capture_v1_translation();

            create function private.reject_translation_edit() returns trigger
            language plpgsql set search_path = '' as $$
            begin
                raise exception 'Publish a new word version to change a translation'
                    using errcode = '23514';
            end $$;
            revoke all on function private.reject_translation_edit() from public;
            create trigger immutable_translation before update or delete on public.word_version_translations
                for each row execute function private.reject_translation_edit();

            -- The immutable pair is the prompt snapshot. V1 issues only Russian questions.
            alter table public.assignment_items
                add column prompt_language text not null default 'ru',
                add foreign key (word_version_id, prompt_language)
                    references public.word_version_translations(word_version_id, language_code);
            alter table public.review_session_questions
                add column prompt_language text not null default 'ru',
                add foreign key (word_version_id, prompt_language)
                    references public.word_version_translations(word_version_id, language_code);
        """)
    ]
