from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("student_port", "0011_dictionary_publish")]
    operations = [
        migrations.RunSQL(
            """
            create table private.progress_revision (
                student_id uuid primary key references public.profiles(id) on delete cascade,
                revision uuid not null default gen_random_uuid()
            );
            revoke all on private.progress_revision from public, anon, authenticated;

            -- A fresh token committed with the answer invalidates every worker, even
            -- when the write came from another application or a direct SQL import.
            create function private.bump_progress_revision() returns trigger
            language plpgsql security definer set search_path = '' as $$
            begin
                if tg_op = 'DELETE' or (tg_op = 'UPDATE' and old.student_id <> new.student_id) then
                    insert into private.progress_revision(student_id) values (old.student_id)
                    on conflict (student_id) do update set revision = excluded.revision;
                end if;
                if tg_op <> 'DELETE' then
                    insert into private.progress_revision(student_id) values (new.student_id)
                    on conflict (student_id) do update set revision = excluded.revision;
                end if;
                return null;
            end $$;
            revoke all on function private.bump_progress_revision() from public, anon, authenticated;
            create trigger bump_progress_revision after insert or update or delete
                on public.learner_word_state for each row execute function private.bump_progress_revision();
            create trigger bump_progress_revision after insert or update or delete
                on public.review_history for each row execute function private.bump_progress_revision();

            -- Piggyback the cache key on the live, student-authorized review query.
            create function public.dashboard_review() returns jsonb
            language sql stable security definer set search_path = '' as $$
                select public.review_overview() || jsonb_build_object(
                    'progress_revision', (select revision from private.progress_revision
                                          where student_id = auth.uid()),
                    'progress_day', (now() at time zone 'Asia/Tashkent')::date
                )
            $$;
            revoke all on function public.dashboard_review() from public, anon;
            grant execute on function public.dashboard_review() to authenticated;
            """,
            reverse_sql="""
            drop function public.dashboard_review();
            drop trigger bump_progress_revision on public.review_history;
            drop trigger bump_progress_revision on public.learner_word_state;
            drop function private.bump_progress_revision();
            drop table private.progress_revision;
            """,
        ),
    ]
