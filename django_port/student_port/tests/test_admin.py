from io import BytesIO
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase
from django.urls import reverse
from openpyxl import Workbook

from student_port.models import Account
from student_port.vocabulary_xlsx import VOCABULARY_HEADERS


class AdminPagesTests(TestCase):
    @classmethod
    def _create_account(cls, cursor, tag, name, role):
        email = f"admin-{tag}@example.test"
        account = Account(id=uuid4(), username=email, email=email, display_name=name)
        account.set_password(cls.password)
        account.save(force_insert=True)
        cursor.execute("insert into auth.users (id, email) values (%s, %s)", [account.pk, email])
        cursor.execute(
            "insert into public.profiles (id, display_name, active) values (%s, %s, true)",
            [account.pk, name],
        )
        cursor.execute(
            "insert into public.user_roles (user_id, role) values (%s, %s::public.app_role)",
            [account.pk, role],
        )
        return account

    @classmethod
    def setUpTestData(cls):
        cls.password = uuid4().hex
        with connection.cursor() as cursor:
            cls.admin = cls._create_account(cursor, "admin", "Администратор", "admin")
            cls.teacher = cls._create_account(cursor, "teacher", "Преподаватель", "teacher")
            cls.manager = cls._create_account(cursor, "manager", "Менеджер", "manager")
            cls.student = cls._create_account(cursor, "student", "Ученик", "student")

    def login(self, account, client=None):
        if client is None:
            client = self.client
        self.assertTrue(client.login(username=account.username, password=self.password))

    def _save_group_form(self, **overrides):
        form = {
            "id": str(uuid4()),
            "mode": "create",
            "name": "Группа Админа",
            "level": "Beginner",
            "start": "2026-12-14",
            "teacher": str(self.teacher.pk),
            "manager": str(self.manager.pk),
            "students": [str(self.student.pk)],
        }
        form.update(overrides)
        return form

    @staticmethod
    def _xlsx_bytes(rows):
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(list(VOCABULARY_HEADERS))
        for row in rows:
            sheet.append(list(row))
        buffer = BytesIO()
        workbook.save(buffer)
        return buffer.getvalue()

    def _upload(self, filename, data):
        return SimpleUploadedFile(
            filename,
            data,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

    def test_anonymous_admin_pages_redirect_to_login(self):
        for name in ("admin_groups", "admin_vocabulary", "admin_review"):
            with self.subTest(name=name):
                url = reverse(name)
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                target = urlsplit(response["Location"])
                self.assertEqual(target.path, reverse("login"))
                self.assertEqual(parse_qs(target.query).get("next"), [url])

    def test_teacher_cannot_access_admin_pages(self):
        self.login(self.teacher)
        for name in ("admin_groups", "admin_vocabulary", "admin_review"):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 404)

    def test_admin_sees_groups_page(self):
        self.login(self.admin)
        page = self.client.get(reverse("admin_groups"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Учебные группы")
        self.assertContains(page, "Групп пока нет.")

    def test_admin_sees_vocabulary_and_review_pages(self):
        self.login(self.admin)
        self.assertContains(self.client.get(reverse("admin_vocabulary")), "Импорт словаря")
        self.assertContains(self.client.get(reverse("admin_review")), "Настройки повторения")

    def test_admin_sees_calendar_page(self):
        self.login(self.admin)
        with connection.cursor() as cursor:
            cursor.execute(
                "insert into public.groups (id, name, level, starts_on) values (%s, %s, 'Beginner', '2026-12-14') returning id",
                [uuid4(), "Календарная группа"],
            )
            (group_id,) = cursor.fetchone()
        page = self.client.get(reverse("admin_group_calendar", args=[group_id]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Календарь группы «Календарная группа»")

    def test_calendar_settings_save(self):
        self.login(self.admin)
        with connection.cursor() as cursor:
            cursor.execute(
                "insert into public.groups (id, name, level, starts_on) values (%s, %s, 'Beginner', '2026-12-14') returning id",
                [uuid4(), "Календарная группа"],
            )
            (group_id,) = cursor.fetchone()
        url = reverse("admin_group_calendar", args=[group_id])
        response = self.client.post(url, {
            "mode": "settings",
            "from": "2026-12-14",
            "words": "15",
            "weekdays": ["1", "2", "3", "4", "5"],
        })
        self.assertRedirects(response, f"{url}?from=2026-12-14&status=saved", fetch_redirect_response=False)
        with connection.cursor() as cursor:
            cursor.execute("select words_per_day, teaching_days from public.groups where id = %s", [group_id])
            words_per_day, teaching_days = cursor.fetchone()
        self.assertEqual(words_per_day, 15)
        self.assertEqual(sorted(teaching_days), [1, 2, 3, 4, 5])


    def test_save_group_creates_group(self):
        self.login(self.admin)
        form = self._save_group_form()
        response = self.client.post(reverse("admin_groups"), form)
        self.assertRedirects(
            response, f"{reverse('admin_groups')}?status=saved", fetch_redirect_response=False,
        )

        with connection.cursor() as cursor:
            cursor.execute(
                "select id from public.groups where name = %s", [form["name"]],
            )
            group_rows = cursor.fetchall()
            self.assertEqual(len(group_rows), 1)
            (group_id,) = group_rows[0]
            cursor.execute(
                "select count(*) from public.enrollments where group_id = %s and student_id = %s",
                [group_id, self.student.pk],
            )
            self.assertEqual(cursor.fetchone()[0], 1)

        page = self.client.get(reverse("admin_groups"))
        self.assertContains(page, "Группа Админа")

    def test_save_group_invalid_shows_field_error(self):
        self.login(self.admin)
        form = self._save_group_form(name="")
        response = self.client.post(reverse("admin_groups"), form)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Укажите название длиной до 120 символов.")

    def test_xlsx_import_preview_and_commit(self):
        self.login(self.admin)
        rows = [
            ["Beginner", "Unit 1", 1, "apple", "яблоко", "noun", "", "", "", "", "", "", "apple", "apple-primary", "A1"],
            ["Beginner", "Unit 1", 1, "bread", "хлеб", "noun", "", "", "", "", "", "", "bread", "bread-primary", ""],
        ]
        upload = self._upload("vocabulary.xlsx", self._xlsx_bytes(rows))

        response = self.client.post(reverse("admin_vocabulary"), {"action": "preview", "file": upload})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "apple")
        self.assertContains(response, "яблоко")
        self.assertContains(response, "bread")
        self.assertContains(response, "хлеб")
        import_id = response.context["import_id"]
        self.assertIsNotNone(import_id)

        publish = self.client.post(reverse("admin_vocabulary"), {"action": "publish", "id": import_id})
        self.assertEqual(publish.status_code, 200)
        self.assertEqual(publish.context["committed"], 2)

        with connection.cursor() as cursor:
            cursor.execute("select count(*) from public.word_senses where word_key = 'apple'")
            self.assertEqual(cursor.fetchone()[0], 1)
            cursor.execute(
                """
                select count(*) from public.word_versions v
                join public.word_senses s on s.id = v.sense_id
                where s.word_key = 'apple'
                """
            )
            self.assertEqual(cursor.fetchone()[0], 1)

    def test_invalid_xlsx_shows_error(self):
        self.login(self.admin)
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["Level", "Unit", "Day", "Word"])  # missing required columns
        buffer = BytesIO()
        workbook.save(buffer)
        upload = self._upload("vocabulary.xlsx", buffer.getvalue())

        response = self.client.post(reverse("admin_vocabulary"), {"action": "preview", "file": upload})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ошибки в файле")
        self.assertContains(response, "отсутствует столбец Translation")

    def test_review_settings_save(self):
        self.login(self.admin)
        url = reverse("admin_review")
        response = self.client.post(url, {
            "action": "settings",
            "session_limit": "30",
            "short_minutes": "90",
            "day_two": "2",
            "day_week": "7",
            "day_month": "30",
            "day_extended": "60",
        })
        self.assertRedirects(response, f"{url}?status=saved", fetch_redirect_response=False)

        with connection.cursor() as cursor:
            cursor.execute("select session_limit, short_minutes from public.review_settings")
            self.assertEqual(cursor.fetchone(), (30, 90))

    def test_admin_forms_require_csrf(self):
        client = self.client_class(enforce_csrf_checks=True)
        self.login(self.admin, client)
        url = reverse("admin_groups")
        form = self._save_group_form()

        self.assertEqual(client.post(url, form).status_code, 403)

        page = client.get(url)
        self.assertEqual(page.status_code, 200)
        csrf_token = str(page.context["csrf_token"])
        response = client.post(url, {**form, "csrfmiddlewaretoken": csrf_token})
        self.assertRedirects(
            response, f"{reverse('admin_groups')}?status=saved", fetch_redirect_response=False,
        )
