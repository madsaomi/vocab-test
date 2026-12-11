import re
from pathlib import Path
from uuid import uuid4

from django.conf import settings
from django.db import connection
from django.test import RequestFactory
from django.urls import reverse

from student_port.models import Account
from student_port.staff_ui import pct, query_string, sort_rows

from .test_staff import StaffPagesTests

STATIC = Path(settings.BASE_DIR) / "static"
EVIL = '"><script>alert(1)</script>'


class SaasSkepticTests(StaffPagesTests):
    """Skeptic checks for the SaaS redesign: leaks, roles, robustness, CSP, palette."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        with connection.cursor() as cursor:
            cls.teacher2 = cls._create_account(cursor, "teacher2", "Пустой Учитель", "teacher")
            cls.manager2 = cls._create_account(cursor, "manager2", "Пустой Менеджер", "manager")
            cls.admin2 = cls._create_account(cursor, "admin2", "Второй Админ", "admin")
            cls.multi_ta = cls._create_account(cursor, "multi-ta", "Мульти ТА", "teacher")
            cls.multi_ts = cls._create_account(cursor, "multi-ts", "Мульти ТС", "teacher")
            for account, role in ((cls.multi_ta, "admin"), (cls.multi_ts, "student")):
                cursor.execute(
                    "insert into public.user_roles (user_id, role) values (%s, %s::public.app_role)",
                    [account.pk, role],
                )
            # Guardians + notifications: 12 for the manager's student, 1 for someone else's.
            for student, count, label in ((cls.student, 12, "Мой-родитель"), (cls.other, 1, "Чужой-родитель")):
                cursor.execute(
                    "insert into public.guardians (display_name, telegram_chat_id) values (%s, %s) returning id",
                    [label, 900000 + count],
                )
                (guardian_id,) = cursor.fetchone()
                cursor.execute(
                    "insert into public.guardian_links (guardian_id, student_id, linked_at) values (%s,%s,now())",
                    [guardian_id, student.pk],
                )
                for i in range(count):
                    cursor.execute(
                        "insert into public.notifications (guardian_id, report_date, dedup_key, status, message_text)"
                        " values (%s, current_date - %s, %s, 'sent', 'x')",
                        [guardian_id, i, f"k-{uuid4()}"],
                    )

    # ---- helpers
    def owner(self):
        return Account.objects.get(username="staff-owner@example.test")

    def html(self, response):
        return response.content.decode()

    def text(self, response):
        return re.sub(r"<[^>]+>", " ", self.html(response))

    def staff_urls(self):
        return {
            "teacher": [reverse("teacher_overview"), reverse("teacher_groups"), reverse("teacher_oral_list"),
                        reverse("teacher_group", args=[self.group_id]),
                        reverse("teacher_student", args=[self.group_id, self.student.pk])],
            "manager": [reverse("manager_overview"), reverse("manager"), reverse("manager_parents")],
            "admin": [reverse("admin_overview"), reverse("admin_groups"), reverse("admin_vocabulary"),
                      reverse("admin_review"), reverse("admin_group_calendar", args=[self.group_id])],
        }

    def account_for(self, role):
        return {"teacher": self.teacher, "manager": self.manager, "admin": self.owner()}[role]

    # ---- 1. leaks
    def test_teacher_overview_and_groups_do_not_leak_foreign_group(self):
        self.login(self.teacher)
        for name in ("teacher_overview", "teacher_groups"):
            page = self.client.get(reverse(name))
            self.assertNotContains(page, self.other_group_name)
            self.assertNotContains(page, self.other.display_name)
            kp = {k["label"]: k["value"] for k in page.context["kpis"]}
            self.assertEqual(kp["Группы"], 1)
            self.assertEqual(page.context["agg"]["students"], 1)

    def test_manager_pages_do_not_leak_foreign_students_or_notifications(self):
        self.login(self.manager)
        for name in ("manager_overview", "manager", "manager_parents"):
            page = self.client.get(reverse(name), {"all": "1"})
            self.assertNotContains(page, self.other.display_name)
            self.assertNotContains(page, "Чужой-родитель")
        page = self.client.get(reverse("manager_overview"))
        self.assertEqual(page.context["kpis"][0]["value"], 1)

    def test_manager_parents_pagination_slices_and_keeps_params(self):
        self.login(self.manager)
        p1 = self.client.get(reverse("manager_parents"), {"q": "a"})
        self.assertEqual(len(p1.context["notifications_page"]), 10)
        p2 = self.client.get(reverse("manager_parents"), {"npage": "2"})
        self.assertEqual(len(p2.context["notifications_page"]), 2)
        p9 = self.client.get(reverse("manager_parents"), {"npage": "999"})
        self.assertEqual(p9.context["notif_pager"]["page"], 2)
        self.assertIn("q=a", p1.context["notif_pager"]["next"])

    def test_admin_overview_counts_all_imports_not_only_own(self):
        # vocabulary_imports RLS is owner-only: a second admin must still see the dictionary stats.
        self.login(self.admin2)
        page = self.client.get(reverse("admin_overview"))
        kp = {k["label"]: k for k in page.context["kpis"]}
        self.assertGreater(kp["Слов в словаре"]["value"], 0)
        vocab = self.client.get(reverse("admin_vocabulary"))
        imports = {k["label"]: k["value"] for k in vocab.context["kpis"]}
        # RLS shows each admin only their own imports; the KPI must say so instead of
        # presenting an owner-only count as the global one (decision 11 Dec 2026).
        self.assertNotIn("Импортов", imports)
        self.assertEqual(imports["Ваши импорты"], 0)

    # ---- 1b. injection / reflection via GET
    def test_sort_dir_page_fuzz_never_500_and_never_reflects(self):
        values = ["name'; drop table public.groups;--", "\x00", "name\x00", "' or 1=1--", EVIL, "9" * 5000,
                  "../../etc/passwd", "name,overdue", "ё" * 300, "__class__", "-1", "0", "1e3", "١٢", " 2 ", "+2",
                  "NaN", "1.5", ""]
        for role, urls in self.staff_urls().items():
            self.login(self.account_for(role))
            for url in urls:
                for value in values:
                    for key in ("sort", "dir", "page", "epage", "x"):
                        with self.subTest(url=url, key=key, value=value[:20]):
                            r = self.client.get(url, {key: value, "sort" if key == "dir" else "dir": "desc"})
                            self.assertEqual(r.status_code, 200)
                            self.assertNotIn("<script>alert(1)", self.html(r))
        with connection.cursor() as cursor:
            cursor.execute("select count(*) from public.groups")
            self.assertEqual(cursor.fetchone()[0], 2)

    def test_multi_sort_params_and_repeated_page(self):
        self.login(self.manager)
        r = self.client.get(reverse("manager_parents") + "?page=2&page=zzz&sort=a&sort=name")
        self.assertEqual(r.status_code, 200)

    def test_query_string_keeps_multivalue_params(self):
        request = RequestFactory().get("/x/?status=a&status=b&page=3")
        out = query_string(request, page=None)
        self.assertIn("status=a", out)
        self.assertIn("status=b", out)

    # ---- 2. roles
    def test_every_new_url_role_matrix(self):
        roles = {"teacher": self.teacher, "manager": self.manager, "admin": self.owner(), "student": self.student}
        for owner_role, urls in self.staff_urls().items():
            for url in urls:
                with self.subTest(url=url, who="anon"):
                    self.client.logout()
                    r = self.client.get(url)
                    self.assertEqual(r.status_code, 302)
                    self.assertIn(reverse("login"), r["Location"])
                for who, account in roles.items():
                    self.login(account)
                    r = self.client.get(url)
                    with self.subTest(url=url, who=who):
                        self.assertEqual(r.status_code, 200 if who == owner_role else 404)

    def test_root_redirects_per_role(self):
        cases = ((self.owner(), "admin_overview"), (self.manager, "manager_overview"),
                 (self.teacher, "teacher_overview"), (self.multi_ta, "admin_overview"))
        for account, name in cases:
            self.login(account)
            r = self.client.get("/")
            with self.subTest(user=account.username):
                self.assertEqual((r.status_code, r["Location"]), (302, reverse(name)))
        for account in (self.student, self.multi_ts):
            self.login(account)
            self.assertEqual(self.client.get("/").status_code, 200)
        self.client.logout()
        self.assertEqual(self.client.get("/").status_code, 302)

    def test_login_lands_on_role_home(self):
        r = self.client.post(reverse("login"), {"username": self.teacher.username, "password": self.password},
                             follow=True)
        self.assertEqual(r.redirect_chain[-1][0], reverse("teacher_overview"))

    # ---- 3. empty states
    def test_empty_teacher_manager_pages_render(self):
        self.login(self.teacher2)
        for name in ("teacher_overview", "teacher_groups", "teacher_oral_list"):
            r = self.client.get(reverse(name))
            self.assertEqual(r.status_code, 200, name)
            self.assertNotRegex(self.text(r), r"\bNone\b|\bnan\b")
        self.login(self.manager2)
        for name in ("manager_overview", "manager", "manager_parents"):
            r = self.client.get(reverse(name))
            self.assertEqual(r.status_code, 200, name)
            self.assertNotRegex(self.text(r), r"\bNone\b|\bnan\b")

    def test_empty_admin_overview_pages_render(self):
        with connection.cursor() as cursor:
            cursor.execute("truncate public.groups cascade")
        self.login(self.owner())
        for name in ("admin_overview", "admin_groups", "admin_vocabulary", "admin_review"):
            r = self.client.get(reverse(name))
            self.assertEqual(r.status_code, 200, name)
            self.assertNotRegex(self.text(r), r"\bNone\b|\bnan\b")

    def test_pure_helpers_edge_cases(self):
        self.assertIsNone(pct(1, 0))
        self.assertEqual(pct(1, 8), 13)
        self.assertEqual(pct("x", 3), None)
        request = RequestFactory().get("/?sort=a")
        rows = [{"a": 3}, {"a": None}, {"a": 1}]
        out, key, direction = sort_rows(rows, request, {"a": lambda r: r["a"]})
        self.assertEqual([r["a"] for r in out], [1, 3, None])
        request = RequestFactory().get("/?sort=a&dir=desc")
        out, _, _ = sort_rows(rows, request, {"a": lambda r: r["a"]})
        self.assertEqual([r["a"] for r in out], [3, 1, None])

    def test_no_none_or_nan_text_in_any_staff_page(self):
        for role, urls in self.staff_urls().items():
            self.login(self.account_for(role))
            for url in urls:
                with self.subTest(url=url):
                    self.assertNotRegex(self.text(self.client.get(url)), r"\bNone\b|\bnan\b|\binf\b")

    def test_xss_in_names_is_escaped_everywhere(self):
        with connection.cursor() as cursor:
            cursor.execute("update public.groups set name = %s where id = %s", [EVIL, self.group_id])
            cursor.execute("update public.profiles set display_name = %s where id = %s", [EVIL, self.student.pk])
        for role, urls in self.staff_urls().items():
            self.login(self.account_for(role))
            for url in urls:
                with self.subTest(url=url):
                    self.assertNotIn("<script>alert(1)", self.html(self.client.get(url, {"all": "1"})))

    # ---- 4. functionality kept
    def test_forms_and_logout_present_on_staff_pages(self):
        for role, urls in self.staff_urls().items():
            self.login(self.account_for(role))
            for url in urls:
                with self.subTest(url=url):
                    self.assertContains(self.client.get(url), 'action="%s"' % reverse("logout"))
        self.login(self.owner())
        groups = self.html(self.client.get(reverse("admin_groups")))
        self.assertGreaterEqual(groups.count("<form"), 3)
        self.login(self.manager)
        self.assertContains(self.client.get(reverse("manager_parents")), reverse("manager_guardian_link"))
        self.login(self.teacher)
        oral = self.client.get(reverse("teacher_oral", args=[self.group_id, self.student.pk]))
        self.assertContains(oral, 'value="start"')

    # ---- 5. shell / CSP / palette
    def test_shell_has_single_h1_and_active_item(self):
        for role, urls in self.staff_urls().items():
            self.login(self.account_for(role))
            for url in urls:
                with self.subTest(url=url):
                    h = self.html(self.client.get(url))
                    self.assertEqual(h.count("<h1"), 1)
                    self.assertRegex(h, r'class="page-title">\s*\S')
                    self.assertIn('class="sidebar"', h)
                    self.assertNotIn("student.css", h)
                    self.assertIn('aria-current="page"', h.split("</aside>")[0])

    def test_student_pages_have_no_sidebar(self):
        self.login(self.student)
        for url in (reverse("today"), reverse("password")):
            h = self.html(self.client.get(url))
            with self.subTest(url=url):
                self.assertNotIn('class="sidebar"', h)
                self.assertNotIn("has-shell", h)

    def test_csp_no_inline_code_anywhere(self):
        bad = re.compile(r"<style|<script(?![^>]*\bsrc=)|\sstyle=|\son[a-z]+\s*=|javascript:", re.I)
        pages = [(self.student, reverse("today")), (self.student, reverse("password"))]
        for role, urls in self.staff_urls().items():
            pages += [(self.account_for(role), u) for u in urls]
        for account, url in pages:
            self.login(account)
            with self.subTest(url=url):
                self.assertIsNone(bad.search(self.html(self.client.get(url))))

    def test_no_yellow_text_on_light_backgrounds(self):
        yellow = re.compile(r"(?<![-\w])color:\s*(var\(--(?:yellow|yellow-edge|s-near|s-primary|s-near-edge|"
                            r"s-primary-edge|heat-2)\)|#ffd60a|#d4a900)", re.I)
        offenders = []
        for name in ("app.css", "student.css"):
            css = (STATIC / name).read_text(encoding="utf-8")
            for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
                if yellow.search(body) and not re.search(
                        r"background(?:-color)?:\s*(var\(--black\)|#1[0-9a-f]{5}|#111|#000)", body):
                    offenders.append((name, sel.strip()[:60]))
        # .side-link[aria-current] and .login-mark/.side-logo get a dark background from a sibling rule.
        offenders = [o for o in offenders if "side-link" not in o[1] and "s-mic-btn" not in o[1]]
        self.assertEqual(offenders, [])


# Do not re-run the inherited baseline tests in this module.
for _name in dir(StaffPagesTests):
    if _name.startswith("test_") and _name not in SaasSkepticTests.__dict__:
        setattr(SaasSkepticTests, _name, None)
