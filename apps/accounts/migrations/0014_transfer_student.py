from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("student_port", "0013_manage_staff")]
    operations = [
        migrations.RunSQL(
            """
            create function public.transfer_student(source_group uuid, destination_group uuid, pupil uuid)
            returns void language plpgsql security definer set search_path = '' as $$
            declare locked_groups integer;
            begin
              if not private.has_role('admin') then raise insufficient_privilege; end if;
              if source_group is null or destination_group is null or source_group=destination_group then
                raise invalid_parameter_value;
              end if;
              -- Lock in the same order even for opposite-direction transfers. The group editor
              -- also locks the group before editing enrollments, so the two actions serialize.
              perform id from public.groups where id in (source_group,destination_group) order by id for update;
              get diagnostics locked_groups = row_count;
              if locked_groups <> 2 or not exists (
                select 1 from public.profiles p join public.user_roles r on r.user_id=p.id
                where p.id=pupil and p.active and r.role='student'
                  and not exists(select 1 from public.user_roles other where other.user_id=p.id and other.role<>'student')
              ) or not exists (
                select 1 from public.teacher_groups tg join public.profiles p on p.id=tg.teacher_id
                join public.user_roles r on r.user_id=p.id
                where tg.group_id=destination_group and p.active and r.role='teacher'
              ) or not exists (
                select 1 from public.groups g join public.profiles p on p.id=g.manager_id
                join public.user_roles r on r.user_id=p.id
                where g.id=destination_group and p.active and r.role='manager'
              ) then raise invalid_parameter_value; end if;

              update public.enrollments set withdrawn_at=now()
              where group_id=source_group and student_id=pupil and withdrawn_at is null;
              if not found then raise object_not_in_prerequisite_state; end if;

              insert into public.enrollments(group_id,student_id)
              values(destination_group,pupil)
              on conflict(group_id,student_id) do update set withdrawn_at=null
              where public.enrollments.withdrawn_at is not null;
              if not found then raise object_not_in_prerequisite_state; end if;
            end $$;
            revoke all on function public.transfer_student(uuid,uuid,uuid) from public, anon, service_role;
            grant execute on function public.transfer_student(uuid,uuid,uuid) to authenticated;
            """,
            "drop function public.transfer_student(uuid,uuid,uuid)",
        )
    ]
