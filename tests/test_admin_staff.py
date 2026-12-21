from secrets import token_hex
from urllib.parse import urlsplit
from uuid import uuid4

from django.db import ProgrammingError, connection, transaction
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Account
from . import test_admin
from .test_provision import provision


class StaffManagement(TestCase):
    def setUp(self):
        class Fixture(test_admin.AdminPagesTests):
            password = token_hex(16)

        with connection.cursor() as cursor:
            self.admin = Fixture._create_account(cursor, "staff-owner", "Admin", "admin")
            self.teacher = Fixture._create_account(cursor, "old-teacher", "Teacher", "teacher")
            self.student = Fixture._create_account(cursor, "old-student", "Student", "student")
        self.client.force_login(self.admin)
        self.url = reverse("admin_staff")

    def form(self, **values):
        return {"submission": self.client.get(self.url).context["submission"], **values}

    def post(self, **values):
        return self.client.post(self.url, self.form(**values))

    def log_in(self, client, email, password):
        return client.post(reverse("login"), {"username": email, "password": password})

    def test_lifecycle_under_app_role(self):
        provision(token_hex(20))
        with connection.cursor() as cursor:
            cursor.execute("set local session authorization vocab_app")
        try:
            for role in ("teacher", "manager", "admin"):
                with self.subTest(role=role):
                    email = f"{role}-1"
                    form = self.form(action="create", name=f"New {role}", login=email.upper(), role=role)
                    response = self.client.post(self.url, form)
                    self.assertEqual(response.status_code, 200)
                    self.assertIn("no-store", response["Cache-Control"])
                    _, login, password = response.context["credentials"]
                    self.assertEqual(login, email)
                    self.assertRedirects(self.client.post(self.url, form), self.url)
                    self.assertNotContains(self.client.get(self.url), password)
                    duplicate = self.post(action="create", name="Duplicate", login=email, role=role)
                    self.assertContains(duplicate, "Логин уже занят")
                    account = Account.objects.get(username=f"{email}@staff.invalid")
                    self.assertEqual(account.roles(), {role})
                    staff = Client()
                    self.assertEqual(self.log_in(staff, email, password).status_code, 302)
                    self.assertRedirects(staff.get("/"), reverse(f"{role}_overview"), fetch_redirect_response=False)
                    self.assertEqual(staff.get(self.url).status_code, 200 if role == "admin" else 404)
                    data = {"id": account.pk}
                    reset = self.post(action="reset", **data)
                    new = reset.context["credentials"][2]
                    self.assertEqual(urlsplit(staff.get(reverse(f"{role}_overview")).url).path, reverse("login"))
                    self.assertEqual(self.log_in(staff, email, password).status_code, 200)
                    self.assertEqual(self.log_in(staff, email, new).status_code, 302)
                    self.assertRedirects(self.post(action="disable", **data), self.url)
                    self.assertEqual(self.log_in(Client(), email, new).status_code, 200)
                    self.assertRedirects(self.post(action="enable", **data), self.url)
                    self.assertEqual(urlsplit(staff.get(reverse(f"{role}_overview")).url).path, reverse("login"))
                    self.assertEqual(self.log_in(staff, email, new).status_code, 302)
        finally:
            with connection.cursor() as cursor:
                cursor.execute("reset session authorization")

        with connection.cursor() as cursor:
            cursor.execute("""
                select actor_id,operation,subject::text from public.audit_logs
                where relation_name='staff_account' order by id
            """)
            rows = cursor.fetchall()
        self.assertEqual([row[1] for row in rows], ["CREATE", "RESET", "DISABLE", "ENABLE"] * 3)
        for index, (actor, _, subject) in enumerate(rows):
            email = ("teacher", "manager", "admin")[index // 4] + "-1@staff.invalid"
            self.assertEqual(str(actor), str(self.admin.pk))
            self.assertJSONEqual(subject, {"id": str(Account.objects.get(username=email).pk)})

    def test_request_and_target_boundaries(self):
        self.assertRedirects(Client().get(self.url), reverse("login") + "?next=" + self.url)
        enforced = Client(enforce_csrf_checks=True)
        enforced.force_login(self.admin)
        self.assertEqual(enforced.post(self.url, {"action": "disable"}).status_code, 403)
        for account in (self.teacher, self.student):
            enforced.force_login(account)
            self.assertEqual(enforced.get(self.url).status_code, 404)
            self.assertEqual(enforced.post(self.url, {"action": "disable"}).status_code, 403)
        for account in (self.admin, self.student):
            self.assertEqual(self.post(action="reset", id=account.pk).status_code, 404)
        self.assertContains(self.post(action="create", name="Wrong role", login="test-1", role="student"), "Выберите роль сотрудника", status_code=200)
        self.assertContains(self.client.get(self.url), self.teacher.username)
        with connection.cursor() as cursor:
            cursor.execute("insert into public.user_roles(user_id,role) values(%s,'student')", [self.teacher.pk])
        self.assertNotContains(self.client.get(self.url), self.teacher.username)
        self.assertEqual(self.post(action="disable", id=self.teacher.pk).status_code, 404)

    def test_auth_only_address_cannot_be_reused(self):
        with connection.cursor() as cursor:
            cursor.execute("insert into auth.users(id,email) values(%s,%s)", [uuid4(), "Existing@Staff.invalid"])
        response = self.post(action="create", name="Duplicate", login="existing", role="teacher")
        self.assertIsNone(response.context.get("credentials"))
        self.assertFalse(Account.objects.filter(username="existing@staff.invalid").exists())

    def test_disabled_staff_leave_the_list(self):
        self.assertNotContains(self.client.get(self.url), "Отключённые сотрудники")
        self.post(action="disable", id=self.teacher.pk)
        page = self.client.get(self.url)
        self.assertNotContains(page, self.teacher.username)
        self.assertContains(page, "Отключённые сотрудники: 1")
        disabled = self.client.get(self.url, {"disabled": ""})
        self.assertContains(disabled, self.teacher.username)
        self.assertNotContains(disabled, self.admin.username)
        self.post(action="enable", id=self.teacher.pk)
        self.assertContains(self.client.get(self.url), self.teacher.username)

    def test_admin_cannot_act_on_itself(self):
        page = self.client.get(self.url)
        self.assertContains(page, "Это вы")
        self.assertNotContains(page, f'name="id" value="{self.admin.pk}"')
        for action in ("reset", "disable"):
            self.assertEqual(self.post(action=action, id=self.admin.pk).status_code, 404)

    def test_automatic_login_never_clashes_with_students(self):
        _, login, password = self.post(action="create", name="Азиза Каримова", role="teacher").context["credentials"]
        self.assertRegex(login, r"^aziza-k\d{3}$")
        page = self.client.get(self.url)
        self.assertContains(page, login)
        self.assertNotContains(page, "staff.invalid")
        staff = Client()
        self.assertEqual(self.log_in(staff, f" {login.title()} ", f" {password}\n").status_code, 302)  # pasted with spaces
        new = "Own-pass-2026-x"
        changed = staff.post(reverse("password"), {"old_password": f" {password}", "new_password1": f"{new} ", "new_password2": new})
        self.assertEqual(changed.status_code, 302)
        self.assertEqual(self.log_in(Client(), login, new).status_code, 302)
        students = reverse("admin_students")

        def student(value):
            nonce = self.client.get(students).context["submission"]
            return self.client.post(students, {"submission": nonce, "action": "create", "name": "Ученик", "login": value})

        self.assertContains(student(login), "Логин уже занят")
        self.assertEqual(len(student("pupil-1").context["credentials"]), 1)
        self.assertContains(self.post(action="create", name="Учитель", login="pupil-1", role="teacher"), "Логин уже занят")

    def test_both_spellings_share_one_failure_limit(self):
        _, login, password = self.post(action="create", name="Limit", login="limit-1", role="teacher").context["credentials"]
        for value in (login, login + "@staff.invalid", login, login + "@staff.invalid", login):
            self.log_in(Client(), value, "wrong")
        self.assertEqual(self.log_in(Client(), login, password).status_code, 429)

    def test_group_mapping_survives_disable(self):
        with connection.cursor() as cursor:
            cursor.execute("insert into public.groups(name,level,starts_on) values('Synthetic','A1',current_date) returning id")
            group_id = cursor.fetchone()[0]
            cursor.execute("insert into public.teacher_groups values(%s,%s)", [self.teacher.pk, group_id])
        self.assertRedirects(self.post(action="disable", id=self.teacher.pk), self.url)
        with connection.cursor() as cursor:
            cursor.execute("select group_id from public.teacher_groups where teacher_id=%s", [self.teacher.pk])
            self.assertEqual(cursor.fetchone()[0], group_id)

    def test_function_rechecks_actor_target_and_grants(self):
        provision(token_hex(20))
        teacher = Client()
        teacher.force_login(self.teacher)
        function = "private.manage_staff(uuid,uuid,uuid,text,text,text,text,text)"
        with connection.cursor() as cursor:
            for role in ("anon", "authenticated", "service_role", "vocab_app"):
                cursor.execute("select has_function_privilege(%s,%s,'EXECUTE')", [role, function])
                self.assertEqual(cursor.fetchone()[0], role == "vocab_app")
            cursor.execute("select proconfig from pg_proc where oid=%s::regprocedure", [function])
            self.assertEqual(cursor.fetchone()[0], ['search_path=""'])
            cursor.execute("set local session authorization vocab_app")
        try:
            for actor, sid, target in (
                (self.teacher.pk, teacher.session["auth_session_id"], self.teacher.pk),
                (self.admin.pk, uuid4(), self.teacher.pk),
                (self.admin.pk, self.client.session["auth_session_id"], self.student.pk),
                (self.admin.pk, self.client.session["auth_session_id"], self.admin.pk),
            ):
                with self.assertRaises(ProgrammingError), transaction.atomic(), connection.cursor() as cursor:
                    cursor.execute("select private.manage_staff(%s,%s,%s,'disable',null,null,null,null)",
                                   [actor, sid, target])
        finally:
            with connection.cursor() as cursor:
                cursor.execute("reset session authorization")
