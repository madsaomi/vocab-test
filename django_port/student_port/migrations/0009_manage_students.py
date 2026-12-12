from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("student_port", "0008_student_login")]
    operations = [
        migrations.RunSQL(
            """
            create function private.manage_student(actor uuid, sid uuid, target uuid,
                operation text, alias_name text, full_name text, encoded text)
            returns void language plpgsql security definer set search_path = '' as $$
            declare email_id text := alias_name || '@students.invalid';
            begin
              if not exists (
                select 1 from auth.sessions s join public.profiles p on p.id=s.user_id
                join public.user_roles r on r.user_id=p.id
                join public.student_port_account a on a.id=p.id
                where s.id=sid and p.id=actor and r.role='admin' and p.active and a.is_active
                and (s.not_after is null or s.not_after > statement_timestamp())
              ) then raise insufficient_privilege; end if;
              if operation='create' then
                if alias_name is null or alias_name !~ '^[a-z][a-z0-9-]{3,23}$'
                   or full_name is null or length(trim(full_name)) not between 1 and 120
                   or encoded is null or encoded not like 'pbkdf2_sha256$%'
                then raise invalid_parameter_value; end if;
                insert into auth.users(id,email,email_confirmed_at) values(target,email_id,now());
                insert into public.profiles(id,display_name) values(target,full_name);
                insert into public.user_roles(user_id,role) values(target,'student');
                insert into public.student_port_account
                  (id,username,email,student_login,display_name,password,first_name,last_name,
                   is_active,is_superuser,is_staff,date_joined)
                  values(target,email_id,email_id,alias_name,full_name,encoded,'','',true,false,false,now());
                return;
              end if;
              perform 1 from public.student_port_account a where a.id=target
                and not a.is_staff and not a.is_superuser for update;
              if not found or target=actor or
                 not exists(select 1 from public.user_roles where user_id=target and role='student')
                 or exists(select 1 from public.user_roles where user_id=target and role<>'student')
              then raise insufficient_privilege; end if;
              if operation='reset' and encoded like 'pbkdf2_sha256$%' then
                update public.student_port_account set password=encoded where id=target;
              elsif operation in ('disable','enable') then
                update public.profiles set active=(operation='enable') where id=target;
              else raise invalid_parameter_value; end if;
              delete from auth.sessions where user_id=target;
            end $$;
            revoke all on function private.manage_student(uuid,uuid,uuid,text,text,text,text)
              from public, anon, authenticated, service_role;
            """,
            "drop function private.manage_student(uuid,uuid,uuid,text,text,text,text)",
        )
    ]
