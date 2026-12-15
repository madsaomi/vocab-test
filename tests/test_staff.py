from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from tests.assignment_fixtures import issue_day_one

from django.db import connection
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Account

from .test_pages import WORDS


class StaffPagesTests(TestCase):
    @classmethod
    def _create_account(cls, cursor, tag, name, role):
        email = f"staff-{tag}@example.test"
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

    @staticmethod
    def _enroll(cursor, account, group_name, today):
        cursor.execute(
            """
            insert into public.groups (name, level, starts_on)
            values (%s, 'Beginner', %s)
            returning id
            """,
            [group_name, today],
        )
        (group_id,) = cursor.fetchone()
        cursor.execute(
            "insert into public.enrollments (group_id, student_id) values (%s, %s)",
            [group_id, account.pk],
        )
        return group_id

    @staticmethod
    def _insert_vocabulary(cursor, owner):
        cursor.execute(
            """
            insert into public.vocabulary_imports
                (owner_id, file_hash, rows, committed_at, changed_count)
            values (%s, repeat('b', 64), '[]', now() - interval '1 day', %s)
            returning id
            """,
            [owner.pk, len(WORDS)],
        )
        (import_id,) = cursor.fetchone()
        for translation, word in WORDS.items():
            word_key = f"staff-{word}"
            cursor.execute(
                """
                insert into public.word_senses (word_key, sense_key)
                values (%s, 'primary')
                returning id
                """,
                [word_key],
            )
            (sense_id,) = cursor.fetchone()
            cursor.execute(
                """
                insert into public.word_versions
                    (sense_id, version, import_id, content, created_at)
                values (%s, 1, %s, jsonb_build_object(
                    'level', 'Beginner', 'unit', 'Unit 1', 'day', 1,
                    'word', %s::text, 'translation', %s::text,
                    'part_of_speech', 'noun', 'definition', '',
                    'example_1', '', 'example_2', '',
                    'alternative_answers', '[]'::jsonb,
                    'word_key', %s::text, 'sense_key', 'primary'
                ), now() - interval '1 day')
                """,
                [sense_id, import_id, word, translation, word_key],
            )

    @classmethod
    def setUpTestData(cls):
        cls.password = uuid4().hex
        cls.group_name = "Группа Клён"
        cls.other_group_name = "Группа Сосна"
        with connection.cursor() as cursor:
            cls.teacher = cls._create_account(cursor, "teacher", "Анна Преподаватель", "teacher")
            cls.manager = cls._create_account(cursor, "manager", "Марат Менеджер", "manager")
            cls.student = cls._create_account(cursor, "student", "Алина Котова", "student")
            cls.other = cls._create_account(cursor, "other", "Борис Волков", "student")
            owner = cls._create_account(cursor, "owner", "Администратор словаря", "admin")

            cursor.execute("select (now() at time zone 'Asia/Tashkent')::date")
            (today,) = cursor.fetchone()
            cls.group_id = cls._enroll(cursor, cls.student, cls.group_name, today)
            cls.other_group_id = cls._enroll(cursor, cls.other, cls.other_group_name, today)
            cursor.execute(
                "insert into public.teacher_groups (teacher_id, group_id) values (%s, %s)",
                [cls.teacher.pk, cls.group_id],
            )
            cursor.execute(
                "insert into public.manager_students (manager_id, student_id) values (%s, %s)",
                [cls.manager.pk, cls.student.pk],
            )
            cls._insert_vocabulary(cursor, owner)
            issue_day_one(cursor, today)
            cursor.execute(
                """
                select student_id
                from public.assignments
                where student_id in (%s, %s) and assigned_on = %s and study_day = 1
                """,
                [cls.student.pk, cls.other.pk, today],
            )
            assigned = {row[0] for row in cursor.fetchall()}
            if assigned != {cls.student.pk, cls.other.pk}:
                raise AssertionError("Expected day-one assignments for both staff test students")

    def login(self, account, client=None):
        if client is None:
            client = self.client
        self.assertTrue(client.login(username=account.username, password=self.password))

    def test_anonymous_staff_pages_redirect_to_login(self):
        for name in ("teacher_groups", "manager"):
            with self.subTest(name=name):
                url = reverse(name)
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                target = urlsplit(response["Location"])
                self.assertEqual(target.path, reverse("login"))
                self.assertEqual(parse_qs(target.query).get("next"), [url])

    def test_student_cannot_access_staff_pages(self):
        self.login(self.student)
        for name in ("teacher_groups", "manager"):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 404)

    def test_manager_cannot_access_teacher_pages(self):
        self.login(self.manager)
        self.assertEqual(self.client.get(reverse("teacher_groups")).status_code, 404)

    def test_teacher_sees_only_assigned_groups(self):
        self.login(self.teacher)
        page = self.client.get(reverse("teacher_groups"))
        self.assertContains(page, self.group_name)
        self.assertNotContains(page, self.other_group_name)
        other_url = reverse("teacher_group", args=[self.other_group_id])
        self.assertEqual(self.client.get(other_url).status_code, 404)

    def test_teacher_group_report_contains_only_its_students(self):
        self.login(self.teacher)
        page = self.client.get(reverse("teacher_group", args=[self.group_id]))
        self.assertContains(page, self.student.display_name)
        self.assertNotContains(page, self.other.display_name)

    def test_teacher_student_report_requires_access_and_group_membership(self):
        self.login(self.teacher)
        url = reverse("teacher_student", args=[self.group_id, self.student.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        for group_id in (self.group_id, self.other_group_id):
            with self.subTest(group_id=group_id):
                url = reverse("teacher_student", args=[group_id, self.other.pk])
                self.assertEqual(self.client.get(url).status_code, 404)

    def test_invalid_period_is_reset(self):
        for account, url in (
            (self.teacher, reverse("teacher_group", args=[self.group_id])),
            (self.manager, reverse("manager")),
        ):
            with self.subTest(url=url):
                self.login(account)
                page = self.client.get(url, {"from": "2026-13-01"})
                self.assertEqual(page.status_code, 200)
                self.assertIs(page.context["invalid_period"], True)

    def test_manager_sees_only_assigned_students(self):
        self.login(self.manager)
        # The debtors list shows every assigned student («Все» tab); the «С долгами» tab narrows it.
        page = self.client.get(reverse("manager"))
        self.assertContains(page, self.student.display_name)
        self.assertNotContains(page, self.other.display_name)
        page = self.client.get(reverse("manager"), {"show": "debts"})
        self.assertNotContains(page, self.student.display_name)
        self.assertNotContains(page, self.other.display_name)
        parents = self.client.get(reverse("manager_parents"))
        self.assertContains(parents, self.student.display_name)
        self.assertNotContains(parents, self.other.display_name)

    def test_guardian_link_post_requires_csrf_and_displays_code_once(self):
        client = self.client_class(enforce_csrf_checks=True)
        self.login(self.manager, client)
        dashboard_url = reverse("manager_parents")
        link_url = reverse("manager_guardian_link")
        form = {"student_id": str(self.student.pk), "guardian_name": "Родитель Алины"}

        self.assertEqual(client.get(link_url).status_code, 405)
        self.assertEqual(client.post(link_url, form).status_code, 403)

        page = client.get(dashboard_url)
        self.assertEqual(page.status_code, 200)
        csrf_token = str(page.context["csrf_token"])
        response = client.post(link_url, {**form, "csrfmiddlewaretoken": csrf_token})
        self.assertRedirects(
            response, f"{dashboard_url}#guardian-link", fetch_redirect_response=False,
        )

        with connection.cursor() as cursor:
            cursor.execute(
                "select link_code from public.guardian_links where student_id = %s",
                [self.student.pk],
            )
            links = cursor.fetchall()
        self.assertEqual(len(links), 1)
        (code,) = links[0]
        self.assertTrue(code)

        page = client.get(dashboard_url)
        self.assertContains(page, f"/start {code}")
        self.assertNotContains(client.get(dashboard_url), code)

    def test_guardian_link_for_a_foreign_student_shows_an_error_not_404(self):
        self.login(self.manager)
        response = self.client.post(
            reverse("manager_guardian_link"),
            {"student_id": str(self.other.pk), "guardian_name": "Чужой родитель"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Нет прав для привязки этого ученика.")
        with connection.cursor() as cursor:
            cursor.execute("select count(*) from public.guardian_links where student_id = %s", [self.other.pk])
            self.assertEqual(cursor.fetchone()[0], 0)

    def test_groups_navigation_is_only_visible_to_teacher(self):
        self.login(self.teacher)
        page = self.client.get(reverse("teacher_groups"))
        self.assertContains(page, f'href="{reverse("teacher_groups")}" class="side-link" aria-current="page"')
        self.login(self.student)
        page = self.client.get(reverse("today"))
        self.assertNotContains(page, f'href="{reverse("teacher_groups")}"')

    # Role landing and navigation (DESIGN.md §2) ----------------------------------------

    def test_root_opens_each_staff_workspace(self):
        owner = Account.objects.get(username="staff-owner@example.test")
        for account, expected in (
            (self.manager, reverse("manager_overview")),
            (owner, reverse("admin_overview")),
            # Every staff role lands on its overview.
            (self.teacher, reverse("teacher_overview")),
        ):
            with self.subTest(account=account.username):
                self.login(account)
                response = self.client.get(reverse("today"))
                self.assertRedirects(response, expected, fetch_redirect_response=False)

    def test_teacher_with_several_groups_lands_on_the_list(self):
        with connection.cursor() as cursor:
            cursor.execute(
                "insert into public.teacher_groups (teacher_id, group_id) values (%s, %s)",
                [self.teacher.pk, self.other_group_id],
            )
        self.login(self.teacher)
        self.assertRedirects(
            self.client.get(reverse("today")), reverse("teacher_overview"), fetch_redirect_response=False,
        )

    def test_multi_role_user_lands_on_first_role_and_nav_is_ordered(self):
        with connection.cursor() as cursor:
            cursor.execute(
                "insert into public.user_roles (user_id, role) values (%s, 'manager')", [self.teacher.pk],
            )
        self.login(self.teacher)
        self.assertRedirects(self.client.get(reverse("today")), reverse("manager_overview"), fetch_redirect_response=False)
        page = self.client.get(reverse("teacher_groups"))
        labels = [item["label"] for item in page.context["staff_nav"]]
        self.assertEqual(labels, ["Обзор", "Должники", "Родители", "Обзор", "Группы", "Ученики", "Устные проверки"])
        self.assertNotContains(page, "Преподаватель ·")

    def test_nav_shows_only_own_role_sections_and_every_role_has_account_menu(self):
        owner = Account.objects.get(username="staff-owner@example.test")
        expected = {
            self.teacher: ["Обзор", "Группы", "Ученики", "Устные проверки"],
            self.manager: ["Обзор", "Должники", "Родители"],
            owner: ["Обзор", "Ученики", "Группы", "Сотрудники", "Словарь", "Повторение"],
            self.student: None,
        }
        for account, labels in expected.items():
            with self.subTest(account=account.username):
                self.login(account)
                page = self.client.get(reverse("password"))
                self.assertContains(page, "Сменить пароль")
                self.assertContains(page, "Выйти")
                if labels is None:
                    self.assertNotContains(page, 'aria-label="Разделы"')
                else:
                    self.assertEqual([item["label"] for item in page.context["staff_nav"]], labels)

    def test_teacher_oral_section_lists_students_and_is_teacher_only(self):
        self.login(self.teacher)
        page = self.client.get(reverse("teacher_oral_list"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, self.student.display_name)
        self.assertNotContains(page, self.other.display_name)
        self.assertContains(page, reverse("teacher_oral", args=[self.group_id, self.student.pk]))
        self.login(self.manager)
        self.assertEqual(self.client.get(reverse("teacher_oral_list")).status_code, 404)
