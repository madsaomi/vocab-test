from io import BytesIO
from secrets import token_hex

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import Client, TestCase
from django.urls import reverse
from openpyxl import Workbook, load_workbook

from apps.accounts.models import Account
from . import test_admin
from .test_provision import provision


class ReadableLogin(TestCase):
    def test_login_comes_from_the_name_and_never_repeats(self):
        from apps.students.views import readable_login
        self.assertRegex(readable_login("Азиза Каримова", set()), r"^aziza-k\d{3}$")
        self.assertRegex(readable_login("Ájiniyaz Qosbaev", set()), r"^ajiniyaz-q\d{3}$")
        self.assertRegex(readable_login("Ўткир", set()), r"^otkir-\d{3}$")
        used = {f"aziza-k{n}" for n in range(100, 1000)}
        self.assertRegex(readable_login("Азиза Каримова", used), r"^s[0-9a-f]{8}$")

    def test_password_has_no_look_alikes(self):
        from apps.core.admin_helpers import new_password
        passwords = "".join(new_password() for _ in range(200))
        self.assertEqual(len(passwords), 200 * 14)
        self.assertFalse(set(passwords) & set("0O1lI_-"))


class StudentManagement(TestCase):
    def setUp(self):
        class Fixture(test_admin.AdminPagesTests):
            password = token_hex(16)
        fixture = self.fixture = Fixture
        with connection.cursor() as cursor:
            self.admin = fixture._create_account(cursor, "owner", "Admin", "admin")
            self.teacher = fixture._create_account(cursor, "staff", "Staff", "teacher")
        self.client.force_login(self.admin)
        self.url = reverse("admin_students")

    def test_sensitive_actions_require_explicit_disclosure(self):
        self.post({"action": "create", "name": "Алия", "login": "aliya-1"})
        page = self.client.get(self.url)
        self.assertContains(page, "Старый пароль перестанет работать")
        self.assertContains(page, "Алия потеряет доступ")
        for action in ("reset", "disable"):
            self.assertRegex(page.content.decode(), rf'<details class="access-{action}"[^>]*>[^<]*<summary[^>]*>[^<]*</summary>[^<]*<p>[^<]*</p>[^<]*<button[^>]*value="{action}"')

    def post(self, data):
        data["submission"] = self.client.get(self.url).context["submission"]
        return self.client.post(self.url, data)

    def test_lifecycle_as_app(self):
        provision(token_hex(20))
        with connection.cursor() as cursor:
            cursor.execute("set local session authorization vocab_app")
        try:
            form = {"action": "create", "name": "Алия", "login": "Aliya-1"}
            response = self.post(form)
            self.assertEqual(self.client.post(self.url, form).status_code, 302)
            self.assertContains(response, "Данные для входа")
            self.assertIn("no-store", response["Cache-Control"])
            name, login, password = response.context["credentials"][0]
            self.assertEqual(login, "aliya-1")
            self.assertContains(response, f"Пароль: <code>{password}</code>")  # printable slip
            self.assertNotContains(self.client.get(self.url), password)
            student = Account.objects.get(student_login=login)
            other = Client()
            self.assertTrue(other.login(username=login, password=password))
            self.assertEqual(other.get(self.url).status_code, 404)
            data = {"id": str(student.pk)}
            reset = self.post(dict(data, action="reset"))
            new = reset.context["credentials"][0][2]
            self.assertFalse(other.login(username=login, password=password))
            self.assertTrue(other.login(username=login, password=new))
            self.post(dict(data, action="disable"))
            self.assertFalse(other.login(username=login, password=new))
            self.post(dict(data, action="enable"))
            self.assertTrue(other.login(username=login, password=new))
        finally:
            with connection.cursor() as cursor:
                cursor.execute("reset session authorization")

    def test_staff_and_csrf(self):
        self.assertEqual(self.post({"action": "reset", "id": self.teacher.pk}).status_code, 404)
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        self.assertEqual(client.post(self.url, {"action": "create"}).status_code, 403)
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.post(self.url, {"action": "create"}).status_code, 404)

    def upload(self, rows):
        book = Workbook()
        for row in [("Имя", "Логин"), *rows]:
            book.active.append(row)
        data = BytesIO()
        book.save(data)
        return self.post({"action": "import",
            "file": SimpleUploadedFile("students.xlsx", data.getvalue())})

    def upload_to_group(self, rows, group):
        book = Workbook()
        for row in [("Имя", "Логин"), *rows]:
            book.active.append(row)
        data = BytesIO()
        book.save(data)
        return self.post({"action": "import", "group": group,
            "file": SimpleUploadedFile("students.xlsx", data.getvalue())})

    def test_import_into_group_keeps_its_roster(self):
        from uuid import uuid4
        with connection.cursor() as cursor:
            manager = self.fixture._create_account(cursor, "mgr", "Manager", "manager")
            old = self.fixture._create_account(cursor, "old", "Old", "student")
            group = uuid4()
            cursor.execute("insert into public.groups(id, name, level, starts_on, manager_id) "
                           "values (%s, 'Beginner A', 'Beginner', '2026-12-14', %s)", [group, manager.pk])
            cursor.execute("insert into public.teacher_groups(teacher_id, group_id) values (%s, %s)", [self.teacher.pk, group])
            cursor.execute("insert into public.enrollments(group_id, student_id) values (%s, %s)", [group, old.pk])
        page = self.client.get(self.url)
        self.assertContains(page, "Beginner A · Beginner")
        response = self.upload_to_group([("Иван", "ivan"), ("Анна", None)], str(group))
        self.assertEqual(len(response.context["credentials"]), 2)
        self.assertContains(response, "Группа и уровень: Beginner A · Beginner")
        with connection.cursor() as cursor:
            cursor.execute("select count(*) from public.enrollments where group_id = %s and withdrawn_at is null", [group])
            self.assertEqual(cursor.fetchone()[0], 3)
        self.assertContains(self.upload_to_group([("Маша", "masha")], "not-a-group"), "Выберите группу из списка")
        self.assertFalse(Account.objects.filter(student_login="masha").exists())

    def test_import_atomic(self):
        template = self.client.get(self.url, {"template": "xlsx"})
        self.assertEqual(list(load_workbook(BytesIO(template.content)).active.values), [("Имя", "Логин")])
        response = self.upload([("Иван", "ivan"), ("Анна", None)])
        self.assertEqual(len(response.context["credentials"]), 2)
        self.assertContains(self.upload([("Маша", "masha"), ("Иван", "ivan")]), "Логин уже занят")
        self.assertFalse(Account.objects.filter(student_login="masha").exists())
        self.assertContains(self.client.get(self.url, {"q": "ivan"}), "Иван")
