"""Manager lists with 100+ students (DESIGN.md §9) and the exact pronunciation numbers for teachers."""
import re
from uuid import uuid4

from django.db import connection
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Account


def _account(cursor, password, tag, name, role):
    email = f"mlists-{tag}@example.test"
    account = Account(id=uuid4(), username=email, email=email, display_name=name)
    account.set_password(password)
    account.save(force_insert=True)
    cursor.execute("insert into auth.users (id, email) values (%s, %s)", [account.pk, email])
    cursor.execute("insert into public.profiles (id, display_name, active) values (%s, %s, true)", [account.pk, name])
    cursor.execute("insert into public.user_roles (user_id, role) values (%s, %s::public.app_role)", [account.pk, role])
    return account


def _student(cursor, group_id, name, manager=None):
    student_id = uuid4()
    cursor.execute("insert into auth.users (id, email) values (%s, %s)", [student_id, f"{student_id}@example.test"])
    cursor.execute("insert into public.profiles (id, display_name, active) values (%s, %s, true)", [student_id, name])
    cursor.execute("insert into public.user_roles (user_id, role) values (%s, 'student')", [student_id])
    cursor.execute("insert into public.enrollments (group_id, student_id) values (%s, %s)", [group_id, student_id])
    if manager:
        cursor.execute("insert into public.manager_students (manager_id, student_id) values (%s, %s)",
                       [manager.pk, student_id])
    return student_id


class ManagerListPagesTests(TestCase):
    """130 students: 40 linked, 25 waiting for a code, 10 with an expired code, 55 without a parent.
    The first 30 students have an overdue assignment (20 of them are linked-or-not by position)."""

    @classmethod
    def setUpTestData(cls):
        cls.password = uuid4().hex
        with connection.cursor() as cursor:
            cls.manager = _account(cursor, cls.password, "manager", "Марат Менеджер", "manager")
            cls.manager2 = _account(cursor, cls.password, "manager2", "Другой Менеджер", "manager")
            cls.teacher = _account(cursor, cls.password, "teacher", "Анна Учитель", "teacher")
            cursor.execute("select (now() at time zone 'Asia/Tashkent')::date")
            (today,) = cursor.fetchone()
            cursor.execute("insert into public.groups (name, level, starts_on) values ('Группа Клён', 'Beginner', %s) "
                           "returning id", [today])
            (cls.group,) = cursor.fetchone()
            cursor.execute("insert into public.teacher_groups (teacher_id, group_id) values (%s, %s)",
                           [cls.teacher.pk, cls.group])
            cls.students = []
            for index in range(130):
                name = "Алёна Родионова" if index == 7 else f"Ученик {index:03d}"
                cls.students.append(_student(cursor, cls.group, name, cls.manager))
            cls.foreign = _student(cursor, cls.group, "Чужой Ученик", cls.manager2)

            for index, student_id in enumerate(cls.students[:30]):
                cursor.execute(
                    "insert into public.assignments (student_id, group_id, assigned_on, study_day, deadline_at) "
                    "values (%s, %s, %s::date - 1, 1, now() - interval '2 hours')", [student_id, cls.group, today])

            cls.guardians = []
            for index, student_id in enumerate(cls.students[:75]):
                linked, expired = index < 40, index >= 65
                name = "Фатима Родитель" if index == 7 else f"Родитель {index:03d}"
                cursor.execute(
                    "insert into public.guardians (display_name, contact_phone, telegram_chat_id, consent_given_at) "
                    "values (%s, %s, %s, %s) returning id",
                    [name, f"+998 90 000 {index:02d} 00", 8_000_000_000 + index if linked else None,
                     today if linked else None])
                (guardian_id,) = cursor.fetchone()
                cursor.execute(
                    "insert into public.guardian_links (guardian_id, student_id, link_code, link_code_expires_at, linked_at) "
                    "values (%s, %s, %s, now() + make_interval(hours => %s), %s)",
                    [guardian_id, student_id, None if linked else uuid4().hex[:12].upper(),
                     None if linked else (-5 if expired else 40), today if linked else None])
                if linked:
                    cls.guardians.append(guardian_id)
            for number, guardian_id in enumerate(cls.guardians[:14]):
                cursor.execute(
                    "insert into public.notifications (guardian_id, report_date, dedup_key, status, message_text) "
                    "values (%s, %s::date - %s, %s, %s, 'text')",
                    [guardian_id, today, number, f"mlists-{guardian_id}", "sent" if number % 3 else "failed_permanent"])
            # A pronunciation issue must never reach the manager.
            cursor.execute("insert into public.word_senses (word_key, sense_key) values ('mlists-secret', 'p') returning id")
            (sense,) = cursor.fetchone()
            cursor.execute(
                "insert into public.vocabulary_imports (owner_id, file_hash, rows, committed_at) "
                "values (%s, repeat('d', 64), '[]', now()) returning id", [_account(cursor, cls.password, "owner", "Влад", "admin").pk])
            (import_id,) = cursor.fetchone()
            cursor.execute(
                "insert into public.word_versions (sense_id, version, import_id, content) values (%s, 1, %s, "
                "jsonb_build_object('level','Beginner','unit','U','day',1,'word','secretword','translation','тайное',"
                "'word_key','mlists-secret','sense_key','p')) returning id", [sense, import_id])
            (version,) = cursor.fetchone()
            cursor.execute(
                "insert into public.review_history (student_id, sense_id, word_version_id, source_kind, source_key, "
                "checked_at, verdict, pronunciation_status, stage_before, stage_after) "
                "values (%s, %s, %s, 'initial', %s, now(), 'correct', 'issue', 0, 1)",
                [cls.students[0], sense, version, f"{uuid4()}:1"])

    def login(self, account):
        self.assertTrue(self.client.login(username=account.username, password=self.password))

    # --- access -------------------------------------------------------------------------

    def test_manager_pages_are_manager_only(self):
        for name in ("manager", "manager_parents", "manager_overview"):
            url = reverse(name)
            self.client.logout()
            self.assertEqual(self.client.get(url).status_code, 302)
            self.login(self.teacher)
            self.assertEqual(self.client.get(url).status_code, 404)
            self.client.logout()
            self.login(self.manager)
            self.assertEqual(self.client.get(url).status_code, 200)

    def test_manager_sees_only_own_students(self):
        self.login(self.manager)
        for name in ("manager", "manager_parents"):
            page = self.client.get(reverse(name), {"q": "Чужой"})
            self.assertNotContains(page, "Чужой Ученик")
            self.assertEqual(page.context["list_ui"]["total"], 130)
        self.client.logout()
        self.login(self.manager2)
        self.assertContains(self.client.get(reverse("manager")), "Чужой Ученик")

    # --- debtors ----------------------------------------------------------------------------

    def test_debtors_130_students_paginate_by_25(self):
        self.login(self.manager)
        url = reverse("manager")
        first = self.client.get(url)
        self.assertEqual(first.context["pager"]["total"], 130)
        self.assertEqual(len(first.context["visible_students"]), 25)
        self.assertContains(first, "Показано 1–25 из 130")
        # debtors come first
        self.assertTrue(all(row["has_debt"] for row in first.context["visible_students"]))
        self.assertContains(self.client.get(url, {"page": "6"}), "Показано 126–130 из 130")
        names = [row["name"] for n in range(1, 7) for row in self.client.get(url, {"page": n}).context["visible_students"]]
        self.assertEqual(len(set(names)), 130)
        self.assertEqual(self.client.get(url, {"page": "999"}).context["pager"]["page"], 6)

    def test_debtor_tabs_counts_and_filtering(self):
        self.login(self.manager)
        url = reverse("manager")
        page = self.client.get(url)
        tabs = page.context["list_ui"]["tabs"]
        self.assertEqual([t["label"] for t in tabs], ["Все", "С долгами", "Просрочено", "Без привязанного родителя"])
        counts = {t["key"]: t["count"] for t in tabs}
        self.assertEqual(counts, {"all": 130, "debts": 30, "overdue": 30, "no_parent": 90})
        for key, total in (("debts", 30), ("overdue", 30), ("no_parent", 90)):
            filtered = self.client.get(url, {"show": key})
            self.assertEqual(filtered.context["pager"]["total"], total)
        self.assertTrue(all(not r["telegram_linked"] for r in self.client.get(url, {"show": "no_parent"}).context["visible_students"]))
        self.assertContains(self.client.get(url, {"show": "debts"}), 'class="tab is-active"')

    def test_debtor_search_ignores_case_and_yo_and_counts_after_search(self):
        self.login(self.manager)
        url = reverse("manager")
        for query in ("алена", "АЛЁНА", "родионова алёна"):
            page = self.client.get(url, {"q": query})
            self.assertEqual(page.context["pager"]["total"], 1)
            self.assertContains(page, "Алёна Родионова")
        page = self.client.get(url, {"q": "Ученик 00"})
        counts = {t["key"]: t["count"] for t in page.context["list_ui"]["tabs"]}
        self.assertEqual(counts["all"], 10)  # 000..009 without the renamed index 7, plus 100 (words match as substrings)
        empty = self.client.get(url, {"q": "нет такого"})
        self.assertContains(empty, "Никого не нашли по запросу «нет такого»")
        self.assertContains(empty, "Сбросить поиск")

    def test_debtors_keep_sort_and_period_params_in_links(self):
        self.login(self.manager)
        page = self.client.get(reverse("manager"), {
            "q": "Ученик", "sort": "overdue", "dir": "desc", "from": "2026-01-01", "to": "2026-02-01", "page": "2"})
        self.assertEqual(page.status_code, 200)
        nxt = page.context["pager"]["next"]
        for part in ("q=", "sort=overdue", "dir=desc", "from=2026-01-01", "to=2026-02-01", "page=3"):
            self.assertIn(part, nxt)
        tab = next(t for t in page.context["list_ui"]["tabs"] if t["key"] == "debts")["url"]
        self.assertIn("sort=overdue", tab)
        self.assertIn("from=2026-01-01", tab)
        self.assertNotIn("page=", tab)
        self.assertContains(page, 'name="sort" value="overdue"')
        self.assertContains(page, 'name="from" type="date"')

    # --- parents ----------------------------------------------------------------------------

    def test_parents_tabs_counts(self):
        self.login(self.manager)
        url = reverse("manager_parents")
        page = self.client.get(url)
        tabs = page.context["list_ui"]["tabs"]
        self.assertEqual([t["label"] for t in tabs], ["Все", "Привязаны", "Ждут привязки", "Без родителя"])
        self.assertEqual({t["key"]: t["count"] for t in tabs}, {"all": 130, "linked": 40, "pending": 25, "none": 65})
        self.assertEqual(page.context["pager"]["total"], 130)
        self.assertEqual(len(page.context["parent_rows"]), 25)
        for key, total in (("linked", 40), ("pending", 25), ("none", 65)):
            self.assertEqual(self.client.get(url, {"show": key}).context["pager"]["total"], total)
        self.assertContains(self.client.get(url, {"show": "linked"}), "Показано 1–25 из 40")

    def test_parents_search_by_student_or_parent_name(self):
        self.login(self.manager)
        url = reverse("manager_parents")
        by_parent = self.client.get(url, {"q": "фатима"})
        self.assertEqual(by_parent.context["pager"]["total"], 1)
        self.assertContains(by_parent, "Алёна Родионова")
        by_student = self.client.get(url, {"q": "алена"})
        self.assertEqual(by_student.context["pager"]["total"], 1)
        self.assertContains(by_student, "Фатима Родитель")
        self.assertContains(self.client.get(url, {"q": "zzz"}), "Никого не нашли")

    def test_parents_notification_history_has_its_own_pager(self):
        self.login(self.manager)
        url = reverse("manager_parents")
        page = self.client.get(url)
        self.assertEqual(len(page.context["notifications_page"]), 10)
        self.assertEqual(page.context["notif_pager"]["total"], 14)
        second = self.client.get(url, {"npage": "2", "page": "3", "q": "Ученик"})
        self.assertEqual(len(second.context["notifications_page"]), 4)
        self.assertEqual(second.context["pager"]["page"], 3)  # the student list keeps its own page
        self.assertContains(second, "Показано 11–14 из 14")
        self.assertNotContains(second, 'name="npage"')
        self.assertIn("npage=2", second.context["pager"]["next"])

    # --- overview ----------------------------------------------------------------------------

    def test_overview_shows_ten_rows_and_links_to_filtered_lists(self):
        self.login(self.manager)
        page = self.client.get(reverse("manager_overview"))
        self.assertEqual(len(page.context["top_debtors"]), 10)
        self.assertEqual(page.context["debtors_total"], 30)
        self.assertEqual(len(page.context["unlinked_students"]), 10)
        self.assertEqual(page.context["unlinked_total"], 65)
        self.assertContains(page, "Все 30 →")
        self.assertContains(page, f'href="{reverse("manager")}?show=debts"')
        self.assertContains(page, "Все 65 →")
        self.assertContains(page, f'href="{reverse("manager_parents")}?show=none"')

    # --- hostile input / privacy ------------------------------------------------------------

    def test_hostile_parameters_never_500(self):
        self.login(self.manager)
        cases = (
            {"q": "x" * 20_000}, {"q": "\x00"}, {"q": "‮"}, {"page": "9" * 6000}, {"page": "-1"}, {"npage": "zz"},
            {"show": "z" * 3000}, {"show": ["debts", "none"]}, {"sort": "'; drop"}, {"dir": "sideways", "sort": "name"},
            {"from": "bad", "to": "also bad"}, {"from": "2026-12-31", "to": "2026-01-01"}, {"q": ["a", "b"], "page": ["1", "2"]},
            {"all": "1"}, {"details": "x" * 500}, {"student": "not-a-uuid"}, {"k" * 500: "v"},
        )
        for name in ("manager", "manager_parents", "manager_overview"):
            for params in cases:
                with self.subTest(page=name, params=str(params)[:50]):
                    self.assertEqual(self.client.get(reverse(name), params).status_code, 200)

    def test_manager_html_has_no_pronunciation_data(self):
        self.login(self.manager)
        for name in ("manager", "manager_parents", "manager_overview"):
            for params in ({}, {"show": "debts"}, {"q": "Ученик 000"}):
                html = self.client.get(reverse(name), params).content.decode().lower()
                for needle in ("произнош", "pronunciation", "secretword", "тайное", "замечан"):
                    with self.subTest(page=name, needle=needle):
                        self.assertNotIn(needle, html)

    def test_no_horizontal_overflow_hooks(self):
        # 375px: tables stack into cards through data-label cells; no fixed wide table on the manager pages.
        self.login(self.manager)
        for name in ("manager", "manager_parents"):
            html = self.client.get(reverse(name)).content.decode()
            self.assertNotIn("table-wide", html)
            self.assertIn('data-label="Telegram"', html)
            self.assertRegex(html, re.compile(r'<meta name="viewport"[^>]*width=device-width'))


class ExactPronunciationTests(TestCase):
    """«Принято» comes from the report, never from an estimate: accepted + issues = graded attempts."""

    @classmethod
    def setUpTestData(cls):
        cls.password = uuid4().hex
        with connection.cursor() as cursor:
            cls.teacher = _account(cursor, cls.password, "p-teacher", "Анна Учитель", "teacher")
            owner = _account(cursor, cls.password, "p-owner", "Владелец", "admin")
            cursor.execute("select (now() at time zone 'Asia/Tashkent')::date")
            (today,) = cursor.fetchone()
            cursor.execute("insert into public.groups (name, level, starts_on) values ('Группа Дуб', 'Beginner', %s) "
                           "returning id", [today])
            (cls.group,) = cursor.fetchone()
            cursor.execute("insert into public.teacher_groups (teacher_id, group_id) values (%s, %s)",
                           [cls.teacher.pk, cls.group])
            cursor.execute(
                "insert into public.vocabulary_imports (owner_id, file_hash, rows, committed_at) "
                "values (%s, repeat('e', 64), '[]', now()) returning id", [owner.pk])
            (import_id,) = cursor.fetchone()
            cls.mixed = _student(cursor, cls.group, "Мария Смешанная")
            cls.silent = _student(cursor, cls.group, "Сергей Безмикрофона")
            cls.perfect = _student(cursor, cls.group, "Пётр Идеальный")
            cls.assignments = {}
            for student in (cls.mixed, cls.silent, cls.perfect):
                cursor.execute(
                    "insert into public.assignments (student_id, group_id, assigned_on, study_day, deadline_at) "
                    "values (%s, %s, %s::date - 1, 1, now() + interval '5 hours') returning id",
                    [student, cls.group, today])
                (cls.assignments[student],) = cursor.fetchone()

            def history(student, statuses, age="1 hour"):
                for number, status in enumerate(statuses, start=1):
                    cursor.execute("insert into public.word_senses (word_key, sense_key) values (%s, 'p') returning id",
                                   [f"exact-{uuid4()}"])
                    (sense,) = cursor.fetchone()
                    cursor.execute(
                        "insert into public.word_versions (sense_id, version, import_id, content) values (%s, 1, %s, "
                        "jsonb_build_object('level','Beginner','unit','U','day',1,'word',%s,'translation','слово',"
                        "'word_key',%s,'sense_key','p')) returning id", [sense, import_id, f"w{number}", f"k{uuid4()}"])
                    (version,) = cursor.fetchone()
                    cursor.execute(
                        "insert into public.review_history (student_id, sense_id, word_version_id, source_kind, source_key, "
                        "checked_at, verdict, pronunciation_status, stage_before, stage_after) values "
                        "(%s, %s, %s, 'initial', %s, now() - %s::interval, 'correct', %s, 0, 1)",
                        [student, sense, version, f"{cls.assignments[student]}:{uuid4()}", age, status])

            history(cls.mixed, ["correct"] * 5 + ["issue"] * 2 + ["unavailable"] * 3)
            history(cls.silent, ["unavailable"] * 4)
            history(cls.perfect, ["correct"] * 3)
            # Outside the default 30-day period: must not be counted.
            history(cls.perfect, ["issue", "unavailable"], age="60 days")

    def login(self):
        self.assertTrue(self.client.login(username=self.teacher.username, password=self.password))

    def test_group_report_rows_are_exact(self):
        self.login()
        page = self.client.get(reverse("teacher_group", args=[self.group]))
        rows = {row["name"]: row for row in page.context["rows"]}
        mixed = rows["Мария Смешанная"]
        self.assertEqual((mixed["pron_correct"], mixed["pron_issues"], mixed["pron_unavailable"]), (5, 2, 3))
        self.assertEqual(mixed["pron_graded"], 7)
        self.assertEqual(mixed["pron_graded"], mixed["pron_correct"] + mixed["pron_issues"])
        self.assertEqual(mixed["pron_pct"], 71)
        silent = rows["Сергей Безмикрофона"]
        self.assertEqual((silent["pron_correct"], silent["pron_issues"], silent["pron_unavailable"], silent["pron_graded"]),
                         (0, 0, 4, 0))
        self.assertIsNone(silent["pron_pct"])
        perfect = rows["Пётр Идеальный"]
        self.assertEqual((perfect["pron_correct"], perfect["pron_issues"], perfect["pron_pct"]), (3, 0, 100))

    def test_students_page_uses_same_numbers(self):
        self.login()
        page = self.client.get(reverse("teacher_students"))
        rows = {row["name"]: row for row in page.context["rows"]}
        self.assertEqual(rows["Мария Смешанная"]["pron_correct"], 5)
        self.assertContains(page, "замечаний: 2")

    def test_student_card_kpis_are_exact(self):
        self.login()
        page = self.client.get(reverse("teacher_student", args=[self.group, self.mixed]))
        kpis = {item["label"]: item for item in page.context["pron_kpis"]}
        self.assertEqual(kpis["Попыток с оценкой"]["value"], 7)
        self.assertEqual(kpis["Принято"]["value"], 5)
        self.assertEqual(kpis["Замечаний"]["value"], 2)
        self.assertEqual(kpis["Без оценки"]["value"], 3)
        self.assertEqual(kpis["Принято"]["value"] + kpis["Замечаний"]["value"], kpis["Попыток с оценкой"]["value"])
        self.assertContains(page, "71% от попыток с оценкой")

    def test_no_estimate_code_left(self):
        from pathlib import Path
        source = (Path(__file__).resolve().parents[1] / "apps" / "teachers" / "views.py").read_text(encoding="utf-8")
        self.assertNotIn("estimated", source)
        self.assertNotIn("first_total + review_total - unavailable", source)
