from io import BytesIO
from uuid import uuid4

from django.db import connection
from django.test import TestCase
from django.urls import reverse
from openpyxl import Workbook

from apps.accounts.models import Account
from apps.dictionary.vocabulary_xlsx import VOCABULARY_HEADERS

from .test_staff import StaffPagesTests


class StaffSkepticAccessTests(StaffPagesTests):
    """Skeptical access-control checks for teacher/manager/admin pages.

    Baseline happy/deny cases live in test_staff.py and test_admin.py; these
    probe edge cases around IDs, methods, and cross-role POSTs.
    """

    def test_teacher_cannot_read_or_start_oral_for_student_outside_group(self):
        self.login(self.teacher)
        # Same teacher-owned group, but a student enrolled in a different group.
        url = reverse("teacher_oral", args=[self.group_id, self.other.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        response = self.client.post(url, {"action": "start"})
        # Must not leak data and must not create an oral check record.
        self.assertEqual(response.status_code, 404)
        with connection.cursor() as cursor:
            cursor.execute(
                "select count(*) from public.oral_checks where student_id = %s",
                [self.other.pk],
            )
            self.assertEqual(cursor.fetchone()[0], 0)

    def test_teacher_cannot_finish_oral_check_from_another_group(self):
        # Create a real oral check in the other group (teacher is not assigned there).
        with connection.cursor() as cursor:
            cursor.execute(
                """
                insert into public.oral_checks (group_id, student_id, teacher_id)
                values (%s, %s, %s)
                returning id
                """,
                [self.other_group_id, self.other.pk, self.teacher.pk],
            )
            (foreign_check_id,) = cursor.fetchone()
            cursor.execute(
                """
                insert into public.oral_check_items
                    (oral_check_id, position, word_version_id, selection, result)
                select %s, 1, v.id, 'weak', 'correct'
                from public.word_versions v
                limit 1
                """,
                [foreign_check_id],
            )

        self.login(self.teacher)
        url = reverse("teacher_oral", args=[self.other_group_id, self.other.pk])
        # Access to other group itself is denied.
        self.assertEqual(self.client.get(url, {"check": str(foreign_check_id)}).status_code, 404)
        response = self.client.post(url, {"action": "finish", "check_id": str(foreign_check_id)})
        self.assertEqual(response.status_code, 404)
        with connection.cursor() as cursor:
            cursor.execute(
                "select finished_at from public.oral_checks where id = %s",
                [foreign_check_id],
            )
            self.assertIsNone(cursor.fetchone()[0])

    def test_manager_post_endpoints_reject_student_role(self):
        self.login(self.student)
        response = self.client.post(
            reverse("manager_guardian_link"),
            {"student_id": str(self.student.pk), "guardian_name": "X"},
        )
        self.assertEqual(response.status_code, 404)
        with connection.cursor() as cursor:
            cursor.execute("select count(*) from public.guardian_links")
            self.assertEqual(cursor.fetchone()[0], 0)

    def test_admin_post_endpoints_reject_non_admin_roles(self):
        cases = [
            (
                self.teacher,
                reverse("admin_groups"),
                {
                    "id": str(uuid4()),
                    "mode": "create",
                    "name": "X",
                    "level": "Beginner",
                    "start": "2026-12-14",
                    "teacher": str(self.teacher.pk),
                    "manager": str(self.manager.pk),
                },
            ),
            (
                self.manager,
                reverse("admin_groups"),
                {
                    "id": str(uuid4()),
                    "mode": "create",
                    "name": "X",
                    "level": "Beginner",
                    "start": "2026-12-14",
                    "teacher": str(self.teacher.pk),
                    "manager": str(self.manager.pk),
                },
            ),
            (
                self.student,
                reverse("admin_review"),
                {
                    "action": "settings",
                    "session_limit": "20",
                    "short_minutes": "120",
                    "day_two": "2",
                    "day_week": "7",
                    "day_month": "30",
                    "day_extended": "60",
                },
            ),
        ]
        for account, url, payload in cases:
            with self.subTest(user=account.username, url=url):
                self.login(account)
                response = self.client.post(url, payload)
                self.assertEqual(response.status_code, 404)


class AdminSkepticTests(TestCase):
    password = None

    @classmethod
    def _create_account(cls, cursor, tag, name, role):
        email = f"skeptic-admin-{tag}@example.test"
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
            cls.admin = cls._create_account(cursor, "admin", "Админ", "admin")
            cls.teacher = cls._create_account(cursor, "teacher", "Учитель", "teacher")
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
            "name": "Скептик группа",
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

    def _upload(self, name, data, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"):
        from django.core.files.uploadedfile import SimpleUploadedFile

        return SimpleUploadedFile(name, data, content_type=content_type)

    def test_group_save_rejects_non_teacher_in_teacher_slot(self):
        # Source expectation (Next.js/admin UX + server-side role safety in SPEC §2):
        # only real teachers/managers/students may be placed in the corresponding slots.
        self.login(self.admin)
        form = self._save_group_form(teacher=str(self.student.pk))
        response = self.client.post(reverse("admin_groups"), form)
        self.assertNotEqual(response.status_code, 500)
        with connection.cursor() as cursor:
            cursor.execute("select count(*) from public.groups where name = %s", [form["name"]])
            group_count = cursor.fetchone()[0]
            cursor.execute(
                "select count(*) from public.teacher_groups where teacher_id = %s",
                [self.student.pk],
            )
            bad_assignment_count = cursor.fetchone()[0]
        # Expected: group is not created with an invalid teacher assignment.
        self.assertEqual(group_count, 0)
        self.assertEqual(bad_assignment_count, 0)
        # UI should surface an error, not a silent success redirect.
        self.assertNotEqual(response.status_code, 302)

    def test_group_save_rejects_student_role_mismatch_in_roster(self):
        self.login(self.admin)
        form = self._save_group_form(students=[str(self.teacher.pk)])
        response = self.client.post(reverse("admin_groups"), form)
        self.assertNotEqual(response.status_code, 500)
        with connection.cursor() as cursor:
            cursor.execute("select count(*) from public.groups where name = %s", [form["name"]])
            group_count = cursor.fetchone()[0]
            cursor.execute(
                "select count(*) from public.enrollments where student_id = %s",
                [self.teacher.pk],
            )
            bad_enrollment_count = cursor.fetchone()[0]
        self.assertEqual(group_count, 0)
        self.assertEqual(bad_enrollment_count, 0)
        self.assertNotEqual(response.status_code, 302)

    def test_group_save_rejects_duplicate_student_ids_without_500(self):
        self.login(self.admin)
        form = self._save_group_form(students=[str(self.student.pk), str(self.student.pk)])
        response = self.client.post(reverse("admin_groups"), form)
        # Duplicate IDs in the same POST must not crash the page.
        self.assertNotEqual(response.status_code, 500)
        with connection.cursor() as cursor:
            cursor.execute("select count(*) from public.groups where name = %s", [form["name"]])
            group_count = cursor.fetchone()[0]
        # Either clean success (deduped) or clean validation error is acceptable;
        # a half-created group / broken state is not.
        if response.status_code == 302:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select count(*) from public.enrollments e
                    join public.groups g on g.id = e.group_id
                    where g.name = %s and e.student_id = %s
                    """,
                    [form["name"], self.student.pk],
                )
                self.assertEqual(cursor.fetchone()[0], 1)

    def test_calendar_invalid_group_id_does_not_leak_existence_to_non_admin(self):
        self.login(self.teacher)
        missing = uuid4()
        # Non-admin must not access admin calendar at all.
        response = self.client.get(reverse("admin_group_calendar", args=[missing]))
        self.assertEqual(response.status_code, 404)

    def test_admin_calendar_post_requires_csrf(self):
        client = self.client_class(enforce_csrf_checks=True)
        self.login(self.admin, client)
        with connection.cursor() as cursor:
            cursor.execute(
                "insert into public.groups (id, name, level, starts_on) values (%s, %s, 'Beginner', '2026-12-14')",
                [uuid4(), "CSRF Calendar"],
            )
            cursor.execute("select id from public.groups where name='CSRF Calendar'")
            (group_id,) = cursor.fetchone()
        url = reverse("admin_group_calendar", args=[group_id])
        response = client.post(
            url,
            {"mode": "settings", "from": "2026-12-14", "words": "10", "weekdays": ["1"]},
        )
        self.assertEqual(response.status_code, 403)

    def test_admin_review_post_requires_csrf(self):
        client = self.client_class(enforce_csrf_checks=True)
        self.login(self.admin, client)
        url = reverse("admin_review")
        response = client.post(
            url,
            {
                "action": "settings",
                "session_limit": "20",
                "short_minutes": "120",
                "day_two": "2",
                "day_week": "7",
                "day_month": "30",
                "day_extended": "60",
            },
        )
        self.assertEqual(response.status_code, 403)

    def test_vocabulary_preview_rejects_non_xlsx_without_500(self):
        self.login(self.admin)
        upload = self._upload("words.txt", b"not an xlsx", content_type="text/plain")
        response = self.client.post(reverse("admin_vocabulary"), {"action": "preview", "file": upload})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Выберите файл .xlsx.")

    def test_vocabulary_preview_empty_file_shows_error_not_500(self):
        self.login(self.admin)
        upload = self._upload(
            "empty.xlsx",
            b"",
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response = self.client.post(reverse("admin_vocabulary"), {"action": "preview", "file": upload})
        # Source behavior: invalid file should produce a user-visible error.
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["errors"])

    def test_review_mapping_rejects_duplicate_levels(self):
        self.login(self.admin)
        response = self.client.post(
            reverse("admin_review"),
            {
                "action": "mapping",
                "level": ["Beginner", "Beginner"],
                "cefr": ["A1", "A2"],
            },
        )
        # Should not save conflicting mapping; redirect with invalid or render error.
        self.assertNotEqual(response.status_code, 500)
        with connection.cursor() as cursor:
            cursor.execute(
                "select count(*) from public.review_level_cefr where level = lower('Beginner')"
            )
            count = cursor.fetchone()[0]
        self.assertLessEqual(count, 1)
        if response.status_code == 302:
            self.assertIn("status=", response["Location"])

    def test_review_mapping_rejects_invalid_cefr(self):
        self.login(self.admin)
        response = self.client.post(
            reverse("admin_review"),
            {
                "action": "mapping",
                "level": ["Beginner"],
                "cefr": ["Z9"],
            },
        )
        self.assertNotEqual(response.status_code, 500)
        with connection.cursor() as cursor:
            cursor.execute(
                "select count(*) from public.review_level_cefr where level = lower('Beginner') and cefr = 'Z9'"
            )
            self.assertEqual(cursor.fetchone()[0], 0)

    def test_group_save_invalid_date_is_rejected_cleanly(self):
        self.login(self.admin)
        form = self._save_group_form(start="2026-02-30")
        response = self.client.post(reverse("admin_groups"), form)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Укажите корректную дату старта.")
        with connection.cursor() as cursor:
            cursor.execute("select count(*) from public.groups where name = %s", [form["name"]])
            self.assertEqual(cursor.fetchone()[0], 0)
