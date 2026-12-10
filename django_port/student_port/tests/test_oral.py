from urllib.parse import parse_qs, urlsplit
from uuid import UUID

from django.db import connection
from django.test import TestCase
from django.urls import reverse

from . import test_staff


class TeacherOralTests(TestCase):
    _create_account = classmethod(test_staff.StaffPagesTests._create_account.__func__)
    _enroll = staticmethod(test_staff.StaffPagesTests._enroll)
    _insert_vocabulary = staticmethod(test_staff.StaffPagesTests._insert_vocabulary)
    login = test_staff.StaffPagesTests.login

    @classmethod
    def setUpTestData(cls):
        test_staff.StaffPagesTests.setUpTestData.__func__(cls)
        with connection.cursor() as cursor:
            cls.other_teacher = cls._create_account(
                cursor, "oral-other-teacher", "Ирина Преподаватель", "teacher",
            )
            cursor.execute(
                "insert into public.teacher_groups (teacher_id, group_id) values (%s, %s)",
                [cls.other_teacher.pk, cls.other_group_id],
            )

    def setUp(self):
        self.url = reverse("teacher_oral", args=[self.group_id, self.student.pk])

    def _checks(self):
        with connection.cursor() as cursor:
            cursor.execute(
                """
                select id, teacher_id, started_at, finished_at, finished_by
                from public.oral_checks
                where group_id = %s and student_id = %s
                order by id
                """,
                [self.group_id, self.student.pk],
            )
            return cursor.fetchall()

    def _items(self, check_id):
        with connection.cursor() as cursor:
            cursor.execute(
                """
                select i.position, i.word_version_id, v.content->>'translation',
                       v.content->>'word', i.result, i.pronunciation, i.spelling, i.note
                from public.oral_check_items i
                join public.word_versions v on v.id = i.word_version_id
                where i.oral_check_id = %s
                order by i.position
                """,
                [check_id],
            )
            return cursor.fetchall()

    def test_group_teacher_sees_oral_page(self):
        self.login(self.teacher)
        response = self.client.get(self.url)

        self.assertContains(response, "<h1 class=\"page-title\">Устные проверки</h1>", html=True)
        self.assertContains(response, f"{self.student.display_name} · {self.group_name}")
        self.assertContains(response, "Сформировать набор слов")
        self.assertContains(response, "Проверок пока нет.")
        self.assertEqual(self._checks(), [])

    def test_other_teacher_student_and_manager_cannot_open_oral_page(self):
        for account in (self.other_teacher, self.student, self.manager):
            with self.subTest(account=account.display_name):
                client = self.client_class()
                self.login(account, client)

                response = client.get(self.url)

                self.assertNotContains(response, self.student.display_name, status_code=404)
                self.assertNotContains(response, "Сформировать набор слов", status_code=404)
        self.assertEqual(self._checks(), [])

    def test_anonymous_visitor_is_redirected_to_login(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 302)
        target = urlsplit(response["Location"])
        self.assertEqual(target.path, reverse("login"))
        self.assertEqual(parse_qs(target.query).get("next"), [self.url])
        self.assertEqual(self._checks(), [])

    def test_start_and_finish_oral_check_and_retry_finish(self):
        client = self.client_class(enforce_csrf_checks=True)
        self.login(self.teacher, client)
        page = client.get(self.url)
        self.assertContains(page, "Сформировать набор слов")
        start_form = {
            "action": "start",
            "csrfmiddlewaretoken": str(page.context["csrf_token"]),
        }

        response = client.post(self.url, start_form)

        self.assertEqual(response.status_code, 302)
        location = urlsplit(response["Location"])
        self.assertEqual(location.path, self.url)
        check_ids = parse_qs(location.query).get("check", [])
        self.assertEqual(len(check_ids), 1)
        check_id = UUID(check_ids[0])
        check_url = f"{self.url}?check={check_id}"
        self.assertRedirects(response, check_url, fetch_redirect_response=False)

        checks = self._checks()
        self.assertEqual(len(checks), 1)
        started_at = checks[0][2]
        self.assertIsNotNone(started_at)
        self.assertEqual(checks, [(check_id, self.teacher.pk, started_at, None, None)])

        items = self._items(check_id)
        self.assertTrue(items)
        self.assertLessEqual(len(items), 15)
        page = client.get(check_url)
        self.assertContains(page, "Сохранить результаты")
        self.assertContains(page, f'name="check_id" value="{check_id}"')

        finish_form = {
            "action": "finish",
            "check_id": str(check_id),
        }
        expected_items = []
        for index, item in enumerate(items):
            position, version_id, prompt, word, *grades = item
            self.assertEqual(grades, [None, None, None, None])
            self.assertContains(page, f'name="result-{position}"')
            self.assertContains(
                page,
                f'<legend>{prompt} — <strong lang="en" class="term">{word}</strong></legend>',
                html=True,
            )
            result = "correct" if index == 0 else "incorrect"
            note = "Повторить произношение" if index == 0 else ""
            finish_form.update({
                f"result-{position}": result,
                f"pronunciation-{position}": "issue",
                f"spelling-{position}": "correct",
                f"note-{position}": note,
            })
            expected_items.append(
                (position, version_id, prompt, word, result, "issue", "correct", note or None)
            )

        self.assertEqual(client.post(self.url, finish_form).status_code, 403)
        self.assertEqual(self._checks(), checks)
        self.assertEqual(self._items(check_id), items)

        finish_form["csrfmiddlewaretoken"] = str(page.context["csrf_token"])
        response = client.post(self.url, finish_form)

        self.assertRedirects(
            response, f"{check_url}&status=saved", fetch_redirect_response=False,
        )
        finished_checks = self._checks()
        self.assertEqual(len(finished_checks), 1)
        finished_at = finished_checks[0][3]
        self.assertIsNotNone(finished_at)
        self.assertEqual(
            finished_checks,
            [(check_id, self.teacher.pk, started_at, finished_at, self.teacher.pk)],
        )
        self.assertEqual(self._items(check_id), expected_items)

        result_page = client.get(response["Location"])
        self.assertContains(result_page, "Результаты устной проверки сохранены.")
        self.assertContains(result_page, "Результат проверки")
        self.assertContains(result_page, "Требуется коррекция")
        self.assertContains(result_page, "Повторить произношение")
        self.assertNotContains(result_page, 'name="action" value="finish"')

        history_page = client.get(self.url)
        self.assertContains(history_page, 'id="oral-history-title"')
        self.assertContains(history_page, f'href="{check_url}"', count=1)
        self.assertContains(history_page, f"1 из {len(items)} верно", count=1)

        first_position = items[0][0]
        retry_form = {
            **finish_form,
            f"result-{first_position}": "skipped",
            f"note-{first_position}": "Повторная отправка",
        }
        retry = client.post(self.url, retry_form)

        self.assertEqual(retry.status_code, 302)
        retry_location = urlsplit(retry["Location"])
        self.assertEqual(retry_location.path, self.url)
        self.assertEqual(parse_qs(retry_location.query).get("check"), [str(check_id)])
        self.assertEqual(self._checks(), finished_checks)
        self.assertEqual(self._items(check_id), expected_items)
        self.assertContains(client.get(self.url), f'href="{check_url}"', count=1)

    def test_start_without_csrf_does_not_create_a_check(self):
        client = self.client_class(enforce_csrf_checks=True)
        self.login(self.teacher, client)
        self.assertContains(client.get(self.url), "Сформировать набор слов")

        response = client.post(self.url, {"action": "start"})

        self.assertEqual(response.status_code, 403)
        self.assertEqual(self._checks(), [])
        self.assertContains(client.get(self.url), "Проверок пока нет.")
