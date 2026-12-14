"""Lists that may reach 100+ rows (DESIGN.md §9): helpers and the teacher pages built on them."""
from uuid import uuid4

from django.db import connection
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse

from apps.accounts.models import Account
from apps.core.staff_ui import fold_text, list_search, search_rows, staff_list

TABS = (
    ("all", "Все", None),
    ("even", "Чётные", lambda row: row["n"] % 2 == 0),
    ("big", "Большие", lambda row: row["n"] >= 50),
)


def _rows(count=130):
    return [{"n": n, "name": f"Ученик {n:03d}"} for n in range(count)]


class ListHelperTests(SimpleTestCase):
    factory = RequestFactory()

    def get(self, **params):
        return self.factory.get("/x/", params)

    def test_fold_and_search_ignore_case_and_yo(self):
        self.assertEqual(fold_text("ЁжиК Алёна"), "ежик алена")
        rows = [{"name": "Алёна Котова"}, {"name": "Борис Волков"}, {"name": "Артём Елисеев"}]
        text = lambda row: row["name"]
        self.assertEqual([r["name"] for r in search_rows(rows, "алена", text)], ["Алёна Котова"])
        self.assertEqual([r["name"] for r in search_rows(rows, "АЛЁНА", text)], ["Алёна Котова"])
        self.assertEqual([r["name"] for r in search_rows(rows, "артем", text)], ["Артём Елисеев"])
        self.assertEqual([r["name"] for r in search_rows(rows, "ков", text)], ["Борис Волков"])
        self.assertEqual([r["name"] for r in search_rows(rows, "борис ков", text)], ["Борис Волков"])
        self.assertEqual(len(search_rows(rows, "   ", text)), 3)

    def test_search_term_is_cleaned_and_limited(self):
        self.assertEqual(list_search(self.get(q="  Анна  ")), "Анна")
        self.assertEqual(len(list_search(self.get(q="я" * 10_000))), 80)
        self.assertEqual(list_search(self.get(q="a\x00b")), "")
        self.assertEqual(list_search(self.get(q="a‮b")), "")
        self.assertEqual(list_search(self.get()), "")

    def test_tab_counts_are_computed_after_search(self):
        _, ui, _ = staff_list(_rows(), self.get(), text=lambda r: r["name"], tabs=TABS)
        self.assertEqual([t["count"] for t in ui["tabs"]], [130, 65, 80])
        _, ui, _ = staff_list(_rows(), self.get(q="05"), text=lambda r: r["name"], tabs=TABS)
        # "05" is in 005, 050..059 and 105: 5 even rows, 11 of them >= 50.
        self.assertEqual([t["count"] for t in ui["tabs"]], [12, 5, 11])
        self.assertTrue(ui["tabs"][0]["active"])

    def test_active_tab_filters_rows_and_unknown_tab_means_all(self):
        rows, ui, pager = staff_list(_rows(), self.get(show="even"), text=lambda r: r["name"], tabs=TABS)
        self.assertEqual(pager["total"], 65)
        self.assertTrue(all(r["n"] % 2 == 0 for r in rows))
        self.assertEqual(ui["show"], "even")
        _, ui, pager = staff_list(_rows(), self.get(show="nope"), text=lambda r: r["name"], tabs=TABS)
        self.assertEqual(pager["total"], 130)
        self.assertEqual(ui["show"], "")

    def test_pagination_ranges(self):
        rows, _, pager = staff_list(_rows(), self.get(page="2"), text=lambda r: r["name"], tabs=TABS)
        self.assertEqual((pager["first"], pager["last"], pager["total"], pager["pages"]), (26, 50, 130, 6))
        self.assertEqual(len(rows), 25)
        self.assertEqual(rows[0]["n"], 25)
        _, _, pager = staff_list(_rows(), self.get(page="6"), text=lambda r: r["name"], tabs=TABS)
        self.assertEqual((pager["first"], pager["last"]), (126, 130))
        self.assertIsNone(pager["next"])

    def test_page_bounds_and_junk_never_raise(self):
        for junk in ("0", "-3", "999", "abc", "", "9" * 5000, "１２", "1.5", "1e3", "\x00"):
            with self.subTest(page=junk):
                rows, _, pager = staff_list(_rows(), self.get(page=junk), text=lambda r: r["name"], tabs=TABS)
                self.assertTrue(1 <= pager["page"] <= pager["pages"])
                self.assertTrue(rows)

    def test_huge_or_hostile_values_do_not_raise(self):
        request = self.factory.get("/x/", {
            "q": ["x" * 100_000, "\x00", "ё"], "show": "y" * 5000, "page": "z" * 5000, "sort": "w" * 999,
            "k" * 500: "v",
        })
        rows, ui, pager = staff_list(_rows(), request, text=lambda r: r["name"], tabs=TABS)
        self.assertIsInstance(rows, list)
        self.assertLessEqual(len(ui["query"]), 80)

    def test_links_keep_other_params_and_reset_page(self):
        request = self.get(q="Ученик", show="even", page="2", sort="name", dir="desc", **{"from": "2026-12-01"})
        _, ui, pager = staff_list(_rows(), request, text=lambda r: r["name"], tabs=TABS)
        tab = next(t for t in ui["tabs"] if t["key"] == "big")["url"]
        self.assertIn("q=", tab)
        self.assertIn("sort=name", tab)
        self.assertIn("show=big", tab)
        self.assertNotIn("page=", tab)
        self.assertIn("page=3", pager["next"])
        self.assertIn("q=", pager["next"])
        self.assertIn("show=even", pager["next"])
        self.assertNotIn("q=", ui["reset_search_url"])
        self.assertIn("show=even", ui["reset_search_url"])
        self.assertNotIn("page=", ui["reset_search_url"])
        names = {name for name, _ in ui["hidden"]}
        self.assertEqual(names, {"sort", "dir", "from"})

    def test_empty_results(self):
        rows, ui, pager = staff_list(_rows(), self.get(q="нет такого"), text=lambda r: r["name"], tabs=TABS)
        self.assertEqual(rows, [])
        self.assertTrue(ui["empty"])
        self.assertTrue(ui["searching"])
        self.assertEqual(pager["first"], 0)
        _, ui, _ = staff_list([], self.get(), text=lambda r: r["name"], tabs=TABS)
        self.assertTrue(ui["empty"])
        self.assertEqual(ui["total"], 0)


class TeacherListPagesTests(TestCase):
    group_a_size = 70
    group_b_size = 60

    @classmethod
    def _account(cls, cursor, tag, name, role):
        email = f"lists-{tag}@example.test"
        account = Account(id=uuid4(), username=email, email=email, display_name=name)
        account.set_password(cls.password)
        account.save(force_insert=True)
        cursor.execute("insert into auth.users (id, email) values (%s, %s)", [account.pk, email])
        cursor.execute("insert into public.profiles (id, display_name, active) values (%s, %s, true)",
                       [account.pk, name])
        cursor.execute("insert into public.user_roles (user_id, role) values (%s, %s::public.app_role)",
                       [account.pk, role])
        return account

    @staticmethod
    def _student(cursor, group_id, name):
        student_id = uuid4()
        cursor.execute("insert into auth.users (id, email) values (%s, %s)", [student_id, f"{student_id}@example.test"])
        cursor.execute("insert into public.profiles (id, display_name, active) values (%s, %s, true)",
                       [student_id, name])
        cursor.execute("insert into public.user_roles (user_id, role) values (%s, 'student')", [student_id])
        cursor.execute("insert into public.enrollments (group_id, student_id) values (%s, %s)", [group_id, student_id])
        return student_id

    @classmethod
    def setUpTestData(cls):
        cls.password = uuid4().hex
        with connection.cursor() as cursor:
            cls.teacher = cls._account(cursor, "teacher", "Анна Учитель", "teacher")
            cls.teacher2 = cls._account(cursor, "teacher2", "Пётр Учитель", "teacher")
            cls.manager = cls._account(cursor, "manager", "Марат Менеджер", "manager")
            owner = cls._account(cursor, "owner", "Владелец словаря", "admin")
            cursor.execute("select (now() at time zone 'Asia/Tashkent')::date")
            (today,) = cursor.fetchone()
            groups = []
            for name, teacher in (("Группа Клён", cls.teacher), ("Группа Дуб", cls.teacher), ("Группа Чужая", cls.teacher2)):
                cursor.execute("insert into public.groups (name, level, starts_on) values (%s, 'Beginner', %s) returning id",
                               [name, today])
                (group_id,) = cursor.fetchone()
                cursor.execute("insert into public.teacher_groups (teacher_id, group_id) values (%s, %s)",
                               [teacher.pk, group_id])
                groups.append(group_id)
            cls.group_a, cls.group_b, cls.group_c = groups

            cursor.execute(
                "insert into public.vocabulary_imports (owner_id, file_hash, rows, committed_at, changed_count) "
                "values (%s, repeat('c', 64), '[]', now() - interval '3 day', 1) returning id", [owner.pk])
            (import_id,) = cursor.fetchone()
            cursor.execute("insert into public.word_senses (word_key, sense_key) values ('lists-harbour', 'primary') returning id")
            (cls.sense_id,) = cursor.fetchone()
            cursor.execute(
                "insert into public.word_versions (sense_id, version, import_id, content, created_at) values "
                "(%s, 1, %s, jsonb_build_object('level','Beginner','unit','Unit 1','day',1,'word','harbour',"
                "'translation','гавань','word_key','lists-harbour','sense_key','primary'), now() - interval '3 day') "
                "returning id", [cls.sense_id, import_id])
            (cls.version_id,) = cursor.fetchone()

            cls.students_a, cls.students_b = [], []
            for index in range(cls.group_a_size):
                name = "Алёна Тестова" if index == 3 else f"Ученик А{index:03d}"
                cls.students_a.append(cls._student(cursor, cls.group_a, name))
            for index in range(cls.group_b_size):
                cls.students_b.append(cls._student(cursor, cls.group_b, f"Ученик Б{index:03d}"))
            cls.foreign = cls._student(cursor, cls.group_c, "Чужой Секретный")

            # 20 debtors in group A (an overdue assignment), 6 of them with pronunciation issues,
            # plus 2 more students with an accepted pronunciation only.
            cls.debtors = cls.students_a[:20]
            for number, student_id in enumerate(cls.debtors + cls.students_b[:2]):
                cursor.execute(
                    "insert into public.assignments (student_id, group_id, assigned_on, study_day, deadline_at) "
                    "values (%s, %s, %s::date - 1, 1, now() - interval '2 hours') returning id",
                    [student_id, cls.group_a if number < 20 else cls.group_b, today])
                (assignment_id,) = cursor.fetchone()
                status = "issue" if number < 6 else "correct" if number >= 20 else None
                if status:
                    cursor.execute(
                        "insert into public.review_history (student_id, sense_id, word_version_id, source_kind, source_key, "
                        "checked_at, verdict, pronunciation_status, stage_before, stage_after) "
                        "values (%s, %s, %s, 'initial', %s, now() - interval '1 hour', 'correct', %s, 0, 1)",
                        [student_id, cls.sense_id, cls.version_id, f"{assignment_id}:1", status])
            cls.issue_student = cls.debtors[0]
            cls.clean_student = cls.students_a[40]

    def login(self, account):
        self.assertTrue(self.client.login(username=account.username, password=self.password))

    # --- access ---------------------------------------------------------------------------

    def test_students_page_is_teacher_only(self):
        url = reverse("teacher_students")
        self.assertEqual(self.client.get(url).status_code, 302)
        self.login(self.manager)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.logout()
        self.login(self.teacher)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_sidebar_has_students_item(self):
        self.login(self.teacher)
        page = self.client.get(reverse("teacher_overview"))
        self.assertContains(page, f'href="{reverse("teacher_students")}"')
        self.assertContains(page, "<span>Ученики</span>")

    def test_teacher_sees_only_own_groups(self):
        self.login(self.teacher)
        page = self.client.get(reverse("teacher_students"), {"q": "Чужой"})
        self.assertNotContains(page, "Чужой Секретный")
        self.assertContains(page, "Никого не нашли по запросу")
        self.assertEqual(self.client.get(reverse("teacher_students")).context["list_ui"]["total"], 130)
        self.client.logout()
        self.login(self.teacher2)
        page = self.client.get(reverse("teacher_students"))
        self.assertContains(page, "Чужой Секретный")
        self.assertNotContains(page, "Ученик А000")
        self.assertEqual(page.context["list_ui"]["total"], 1)

    # --- 130 students ------------------------------------------------------------------

    def test_130_students_paginate_by_25(self):
        self.login(self.teacher)
        url = reverse("teacher_students")
        first = self.client.get(url)
        self.assertEqual(first.context["pager"]["total"], 130)
        self.assertEqual(len(first.context["rows"]), 25)
        self.assertContains(first, "Показано 1–25 из 130")
        self.assertContains(first, "Группа Клён")
        second = self.client.get(url, {"page": "2"})
        self.assertContains(second, "Показано 26–50 из 130")
        last = self.client.get(url, {"page": "6"})
        self.assertContains(last, "Показано 126–130 из 130")
        self.assertEqual(len(last.context["rows"]), 5)
        beyond = self.client.get(url, {"page": "999"})
        self.assertEqual(beyond.status_code, 200)
        self.assertEqual(beyond.context["pager"]["page"], 6)
        names = [row["name"] for page in range(1, 7) for row in self.client.get(url, {"page": page}).context["rows"]]
        self.assertEqual(len(names), 130)
        self.assertEqual(len(set(names)), 130)

    def test_student_in_two_groups_is_one_student_in_kpis(self):
        # A debtor of group A also studies in group B: two rows (a «Группа» column), one person.
        with connection.cursor() as cursor:
            cursor.execute("insert into public.enrollments (group_id, student_id) values (%s, %s)",
                           [self.group_b, self.debtors[0]])
        self.login(self.teacher)
        page = self.client.get(reverse("teacher_students"))
        self.assertEqual(page.context["pager"]["total"], 131)
        kpis = {card["label"]: card["value"] for card in page.context["kpis"]}
        self.assertEqual(kpis["Ученики"], 130)

    def test_aggregate_counts_a_student_once(self):
        from apps.teachers.views import _aggregate
        numeric = ("assigned", "completed", "overdue", "first_correct", "first_total", "final_correct",
                   "final_total", "review_correct", "review_total", "interruptions", "paste_attempts",
                   "active_seconds", "away_seconds", "spelling_errors")
        rows = [
            {"id": 1, "needs_attention": True, "suggest_oral_check": True, "pronunciation_issues": 2},
            {"id": 1, "needs_attention": True, "suggest_oral_check": False, "pronunciation_issues": 1},
            {"id": 2, "needs_attention": False, "suggest_oral_check": False, "pronunciation_issues": 0},
        ]
        for row in rows:
            row.update({key: 0 for key in numeric})
        agg = _aggregate(rows)
        self.assertEqual((agg["students"], agg["attention"], agg["oral"], agg["pron_students"]), (2, 1, 1, 1))

    def test_tabs_and_counts(self):
        self.login(self.teacher)
        url = reverse("teacher_students")
        page = self.client.get(url)
        counts = {t["key"]: t["count"] for t in page.context["list_ui"]["tabs"]}
        self.assertEqual(counts["all"], 130)
        self.assertEqual(counts["debts"], 22)
        self.assertEqual(counts["pron"], 6)
        self.assertGreaterEqual(counts["attention"], 20)
        debts = self.client.get(url, {"show": "debts"})
        self.assertEqual(debts.context["pager"]["total"], 22)
        self.assertTrue(all(row["overdue"] for row in debts.context["rows"]))
        pron = self.client.get(url, {"show": "pron"})
        self.assertEqual(pron.context["pager"]["total"], 6)
        self.assertContains(pron, "замечаний: 1")
        self.assertContains(self.client.get(url, {"show": "debts"}), 'class="tab is-active"')

    def test_search_yo_and_counts_after_search(self):
        self.login(self.teacher)
        url = reverse("teacher_students")
        for query in ("алена", "АЛЁНА", "алёна тест"):
            with self.subTest(query=query):
                page = self.client.get(url, {"q": query})
                self.assertEqual(page.context["pager"]["total"], 1)
                self.assertContains(page, "Алёна Тестова")
        page = self.client.get(url, {"q": "Ученик Б0"})
        counts = {t["key"]: t["count"] for t in page.context["list_ui"]["tabs"]}
        self.assertEqual(counts["all"], 60)
        self.assertEqual(counts["debts"], 2)
        self.assertEqual(counts["pron"], 0)

    def test_links_keep_params_and_search_resets_page(self):
        self.login(self.teacher)
        page = self.client.get(reverse("teacher_students"), {"q": "Ученик", "show": "all", "page": "2", "sort": "name"})
        self.assertIn("q=", page.context["pager"]["next"])
        self.assertIn("sort=name", page.context["pager"]["next"])
        self.assertIn("page=3", page.context["pager"]["next"])
        tab = next(t for t in page.context["list_ui"]["tabs"] if t["key"] == "debts")["url"]
        self.assertIn("q=", tab)
        self.assertNotIn("page=", tab)
        self.assertContains(page, 'name="sort" value="name"')
        self.assertNotContains(page, 'name="page"')

    def test_hostile_parameters_never_500(self):
        self.login(self.teacher)
        url = reverse("teacher_students")
        for params in (
            {"q": "x" * 20_000}, {"q": "\x00"}, {"q": "‮"}, {"page": "9" * 6000}, {"page": "-1"},
            {"show": "z" * 3000}, {"sort": "'; drop"}, {"dir": "sideways", "sort": "name"}, {"sort": "group"},
            {"sort": "pron", "dir": "desc"}, {"from": "bad", "to": "also bad"}, {"q": ["a", "b"], "page": ["1", "2"]},
        ):
            with self.subTest(params=str(params)[:60]):
                self.assertEqual(self.client.get(url, params).status_code, 200)

    def test_empty_search_state_has_reset_link(self):
        self.login(self.teacher)
        page = self.client.get(reverse("teacher_students"), {"q": "ничего"})
        self.assertContains(page, "Никого не нашли по запросу «ничего»")
        self.assertContains(page, "Сбросить поиск")

    # --- overview ------------------------------------------------------------------------

    def test_overview_shows_ten_attention_rows_and_link(self):
        self.login(self.teacher)
        page = self.client.get(reverse("teacher_overview"))
        self.assertEqual(len(page.context["attention_rows"]), 10)
        total = page.context["attention_total"]
        self.assertGreaterEqual(total, 20)
        self.assertContains(page, f"Все {total} →")
        self.assertContains(page, f'href="{reverse("teacher_students")}?show=attention"')

    # --- group report -------------------------------------------------------------------

    def test_group_report_has_search_tabs_pagination_and_pronunciation(self):
        self.login(self.teacher)
        url = reverse("teacher_group", args=[self.group_a])
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.context["pager"]["total"], self.group_a_size)
        self.assertEqual(len(page.context["rows"]), 25)
        self.assertContains(page, "Показано 1–25 из 70")
        self.assertContains(page, ">Произношение<")
        self.assertContains(page, "замечаний: 1")
        self.assertContains(self.client.get(url, {"page": "3"}), "Показано 51–70 из 70")
        found = self.client.get(url, {"q": "алена"})
        self.assertContains(found, "Алёна Тестова")
        self.assertEqual(found.context["pager"]["total"], 1)
        debts = self.client.get(url, {"show": "debts"})
        self.assertEqual(debts.context["pager"]["total"], 20)
        self.assertContains(self.client.get(url, {"q": "zzz"}), "Сбросить поиск")
        self.assertEqual(self.client.get(url, {"page": "x", "q": "\x00", "show": "?"}).status_code, 200)

    def test_foreign_group_report_is_not_available(self):
        self.login(self.teacher)
        self.assertEqual(self.client.get(reverse("teacher_group", args=[self.group_c])).status_code, 404)

    # --- student card ----------------------------------------------------------------------

    def test_attempt_filter_keeps_report_and_resets_page(self):
        self.login(self.teacher)
        url = reverse("teacher_student", args=[self.group_a, self.issue_student])
        page = self.client.get(url, {"answers": "incorrect", "page": 2})
        self.assertTrue(page.context["errors_only"])
        self.assertTrue(page.context["attempts"])
        self.assertEqual(page.context["attempts_page"],
                         [a for a in page.context["attempts"] if a["verdict_label"] == "Неверно"])
        self.assertContains(page, '?answers=all#attempts')

    def test_student_card_pronunciation_section(self):
        self.login(self.teacher)
        page = self.client.get(reverse("teacher_student", args=[self.group_a, self.issue_student]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'id="pronunciation"')
        for label in ("Попыток с оценкой", "Принято", "Замечаний", "Без оценки", "Слова с трудностями"):
            self.assertContains(page, label)
        self.assertEqual([w["word"] for w in page.context["pron_words"]], ["harbour"])
        self.assertEqual(page.context["pron_words"][0]["issues"], 1)
        self.assertEqual(page.context["pron_words"][0]["last_label"], "Замечание к произношению")
        self.assertContains(page, "гавань")
        self.assertNotContains(page, "confidence")

    def test_student_card_without_issues_says_so(self):
        self.login(self.teacher)
        page = self.client.get(reverse("teacher_student", args=[self.group_a, self.clean_student]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Замечаний к произношению нет")
        self.assertEqual(page.context["pron_words"], [])

    def test_student_card_of_foreign_group_is_404(self):
        self.login(self.teacher)
        self.assertEqual(
            self.client.get(reverse("teacher_student", args=[self.group_c, self.foreign])).status_code, 404)

    # --- oral list --------------------------------------------------------------------------

    def test_oral_list_search_and_pagination(self):
        self.login(self.teacher)
        url = reverse("teacher_oral_list")
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.context["others_total"], 130)
        self.assertEqual(len(page.context["others"]), 25)
        self.assertContains(page, "Показано 1–25 из 130")
        self.assertContains(self.client.get(url, {"page": "6"}), "Показано 126–130 из 130")
        found = self.client.get(url, {"q": "алена"})
        self.assertEqual(found.context["others_total"], 1)
        self.assertContains(found, "Алёна Тестова")
        self.assertContains(self.client.get(url, {"q": "нет-такого"}), "Никого не нашли")
        self.assertEqual(self.client.get(url, {"page": "9" * 5000, "rpage": "x", "q": "\x00"}).status_code, 200)


class SeedScaleGuardTests(SimpleTestCase):
    def test_refuses_to_run_outside_debug(self):
        from django.core.management import call_command
        from django.core.management.base import CommandError
        from django.test import override_settings

        with override_settings(DEBUG=False):
            with self.assertRaises(CommandError):
                call_command("seed_scale")
            with self.assertRaises(CommandError):
                call_command("seed_scale", reset=True)
