from secrets import token_hex
from uuid import uuid4

from django.db import connection
from django.http import Http404
from django.test import Client, TestCase
from django.urls import reverse

from apps.core.db import rpc_sync
from . import test_admin


class StudentTransferTests(TestCase):
    def setUp(self):
        class Fixture(test_admin.AdminPagesTests):
            password = token_hex(18)

        self.source, self.destination, self.third = uuid4(), uuid4(), uuid4()
        with connection.cursor() as cursor:
            self.admin = Fixture._create_account(cursor, "transfer-admin", "Synthetic admin", "admin")
            self.old_teacher = Fixture._create_account(cursor, "transfer-old", "Old teacher", "teacher")
            self.new_teacher = Fixture._create_account(cursor, "transfer-new", "New teacher", "teacher")
            self.student = Fixture._create_account(cursor, "transfer-pupil", "Synthetic Transfer Pupil", "student")
            self.manager = Fixture._create_account(cursor, "transfer-manager", "Manager", "manager")
            for group, teacher in ((self.source, self.old_teacher), (self.destination, self.new_teacher),
                                   (self.third, self.new_teacher)):
                cursor.execute("""
                    insert into public.groups(id,name,level,starts_on,manager_id)
                    values(%s,%s,'Beginner','2026-12-01',%s)
                """, [group, f"Group {group}", self.manager.pk])
                cursor.execute("insert into public.teacher_groups values(%s,%s)", [teacher.pk, group])
            cursor.execute("insert into public.enrollments(group_id,student_id) values(%s,%s)",
                           [self.source, self.student.pk])
        self.admin_client = Client(enforce_csrf_checks=True)
        self.admin_client.force_login(self.admin)
        self.groups = reverse("admin_groups")

    def send(self, client=None, csrf=True, **overrides):
        client = client or self.admin_client
        data = {"action": "transfer", "id": self.source,
                "student": self.student.pk, "destination": self.destination, **overrides}
        headers = {}
        if csrf:
            self.assertEqual(client.get(self.groups, {"edit": self.source}).status_code, 200)
            headers["HTTP_X_CSRFTOKEN"] = client.cookies["csrftoken"].value
        return client.post(self.groups, data, **headers)

    def assert_status(self, response, status):
        self.assertEqual(response.status_code, 302)
        self.assertIn(f"status={status}", response.url)

    def memberships(self):
        with connection.cursor() as cursor:
            cursor.execute("select group_id,withdrawn_at is null from public.enrollments where student_id=%s",
                           [self.student.pk])
            return dict(cursor.fetchall())

    def test_one_action_updates_teacher_rosters_and_report_access(self):
        page = self.admin_client.get(self.groups, {"edit": self.source})
        self.assertContains(page, 'value="transfer"')
        self.assertContains(page, "Перевести в другую группу")
        old, new, student = Client(), Client(), Client()
        old.force_login(self.old_teacher)
        new.force_login(self.new_teacher)
        student.force_login(self.student)
        pupil_auth_id = student.session["auth_session_id"]
        old_report = reverse("teacher_student", args=[self.source, self.student.pk])
        new_report = reverse("teacher_student", args=[self.destination, self.student.pk])
        self.assertEqual(old.get(old_report).status_code, 200)
        self.assertEqual(new.get(new_report).status_code, 404)
        self.assert_status(self.send(), "transferred")
        self.assertEqual(self.memberships(), {self.source: False, self.destination: True})
        self.assertEqual(old.get(old_report).status_code, 404)
        self.assertEqual(new.get(new_report).status_code, 200)
        self.assertNotContains(old.get(reverse("teacher_group", args=[self.source])), self.student.display_name)
        self.assertContains(new.get(reverse("teacher_group", args=[self.destination])), self.student.display_name)
        self.assertNotContains(old.get(reverse("teacher_students")), self.student.display_name)
        self.assertContains(new.get(reverse("teacher_students")), self.student.display_name)
        self.assertEqual(student.get(reverse("today")).status_code, 200)
        self.assertEqual(student.session["auth_session_id"], pupil_auth_id)
        self.assert_status(self.send(), "transfer_conflict")
        self.assert_status(self.send(destination=self.third), "transfer_conflict")
        self.assertEqual(self.memberships(), {self.source: False, self.destination: True})

    def test_conflict_invalid_and_wrong_target_do_not_withdraw(self):
        for overrides in ({"destination": self.source}, {"destination": "malformed"},
                          {"destination": uuid4()}, {"student": self.old_teacher.pk}):
            with self.subTest(overrides=overrides):
                self.assert_status(self.send(**overrides), "transfer_invalid")
                self.assertEqual(self.memberships(), {self.source: True})
        with connection.cursor() as cursor:
            cursor.execute("insert into public.enrollments(group_id,student_id) values(%s,%s)",
                           [self.destination, self.student.pk])
        self.assert_status(self.send(), "transfer_conflict")
        self.assertEqual(self.memberships(), {self.source: True, self.destination: True})

    def test_second_write_failure_rolls_back_withdrawal(self):
        with connection.cursor() as cursor:
            cursor.execute("""
                create function pg_temp.reject_destination() returns trigger language plpgsql as $$
                begin if new.group_id = tg_argv[0]::uuid then raise exception 'synthetic insert failure'; end if;
                return new; end $$;
            """)
            cursor.execute(f"""
                create trigger test_reject_destination before insert on public.enrollments
                for each row execute function pg_temp.reject_destination('{self.destination}')
            """)
        self.assert_status(self.send(), "transfer_error")
        self.assertEqual(self.memberships(), {self.source: True})

    def test_sql_acl_and_live_admin_boundaries(self):
        with connection.cursor() as cursor:
            function = "public.transfer_student(uuid,uuid,uuid)"
            for role in ("anon", "authenticated", "service_role"):
                cursor.execute("select has_function_privilege(%s,%s,'EXECUTE')", [role, function])
                self.assertEqual(cursor.fetchone()[0], role == "authenticated")

        teacher = Client()
        teacher.force_login(self.old_teacher)
        for actor, sid in ((self.old_teacher.pk, teacher.session["auth_session_id"]),
                           (self.admin.pk, uuid4())):
            with self.assertRaises(Http404):
                rpc_sync(actor, sid, "transfer_student", source_group=(self.source, "uuid"),
                         destination_group=(self.destination, "uuid"), pupil=(self.student.pk, "uuid"))
        self.assertEqual(self.memberships(), {self.source: True})

    def test_reactivates_previous_destination_membership(self):
        with connection.cursor() as cursor:
            cursor.execute("""
                insert into public.enrollments(group_id,student_id,withdrawn_at,enrolled_on)
                values(%s,%s,now(),'2022-01-01')
            """, [self.destination, self.student.pk])
        self.assert_status(self.send(), "transferred")
        self.assertEqual(self.memberships(), {self.source: False, self.destination: True})
        with connection.cursor() as cursor:
            cursor.execute("""
                select enrolled_on=(now() at time zone 'Asia/Tashkent')::date
                from public.enrollments where group_id=%s and student_id=%s
            """, [self.destination, self.student.pk])
            self.assertTrue(cursor.fetchone()[0])

    def test_destination_without_active_teacher_is_not_eligible(self):
        with connection.cursor() as cursor:
            cursor.execute("update public.profiles set active=false where id=%s", [self.new_teacher.pk])
        page = self.admin_client.get(self.groups, {"edit": self.source})
        self.assertNotContains(page, 'value="transfer"')
        self.assert_status(self.send(), "transfer_invalid")
        self.assertEqual(self.memberships(), {self.source: True})
    def test_role_and_csrf(self):
        self.assertEqual(self.send(csrf=False).status_code, 403)
        for account in (self.old_teacher, self.manager, self.student):
            unauthorized = Client()
            unauthorized.force_login(account)
            self.assertEqual(self.send(client=unauthorized, csrf=False).status_code, 404)
        self.assertEqual(self.memberships(), {self.source: True})
