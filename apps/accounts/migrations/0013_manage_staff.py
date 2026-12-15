from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("student_port", "0012_dashboard_cache")]
    operations = [
        migrations.RunSQL(
            """
            create function private.manage_staff(actor uuid, sid uuid, target uuid,
                action text, staff_role text, email_id text, full_name text, encoded text)
            returns void language plpgsql security definer set search_path = '' as $$
            begin
              if not exists (
                select 1 from auth.sessions s join public.profiles p on p.id=s.user_id
                join public.user_roles r on r.user_id=p.id
                join public.student_port_account a on a.id=p.id
                where s.id=sid and p.id=actor and r.role='admin' and p.active and a.is_active
                and (s.not_after is null or s.not_after > statement_timestamp())
              ) then raise insufficient_privilege; end if;
              if action='create' then
                if staff_role is null or staff_role not in ('teacher','manager')
                   or email_id is null or email_id !~ '^[^[:space:]@]+@[^[:space:]@]+[.][^[:space:]@]+$'
                   or email_id <> lower(email_id) or length(email_id) > 150
                   or email_id like '%@students.invalid'
                   or full_name is null or length(trim(full_name)) not between 1 and 120
                   or encoded is null or encoded not like 'pbkdf2_sha256$%'
                then raise invalid_parameter_value; end if;
                -- Coordinate with the existing owner-side create_admin command.
                perform pg_advisory_xact_lock(1801290425);
                if exists(select 1 from auth.users u where lower(u.email)=email_id and u.deleted_at is null)
                then raise unique_violation; end if;
                insert into auth.users(id,email,email_confirmed_at) values(target,email_id,now());
                insert into public.profiles(id,display_name) values(target,full_name);
                insert into public.user_roles(user_id,role) values(target,staff_role::public.app_role);
                insert into public.student_port_account
                  (id,username,email,student_login,display_name,password,first_name,last_name,
                   is_active,is_superuser,is_staff,date_joined)
                  values(target,email_id,email_id,null,full_name,encoded,'','',true,false,false,now());
              else
                perform 1 from public.student_port_account a where a.id=target
                    and not a.is_staff and not a.is_superuser and a.student_login is null for update;
                if not found or target=actor or (select count(*) from public.user_roles where user_id=target) <> 1
                    or not exists(select 1 from public.user_roles where user_id=target and role in ('teacher','manager'))
                then raise insufficient_privilege; end if;
                if action='reset' and encoded like 'pbkdf2_sha256$%' then
                  update public.student_port_account set password=encoded where id=target;
                elsif action in ('disable','enable') then
                  update public.student_port_account set is_active=(action='enable') where id=target;
                  update public.profiles set active=(action='enable') where id=target;
                else raise invalid_parameter_value; end if;
                delete from auth.sessions where user_id=target;
              end if;
              insert into public.audit_logs(actor_id,source_role,relation_name,operation,subject)
              values(actor,'admin','staff_account',upper(action),jsonb_build_object('id',target));
            end $$;
            revoke all on function private.manage_staff(uuid,uuid,uuid,text,text,text,text,text)
              from public, anon, authenticated, service_role;
            """,
            "drop function private.manage_staff(uuid,uuid,uuid,text,text,text,text,text)",
        )
    ]
