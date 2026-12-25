"""Skeptic checks for the uncommitted «Ясно» redesign (DESIGN.md).

Real bugs are left as failing tests; production code is not touched here."""
import re
from datetime import timedelta
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from uuid import uuid4

from tests.assignment_fixtures import issue_day_one

from django.conf import settings
from django.db import connection
from django.test import TestCase
from django.urls import resolve, reverse

from apps.accounts.models import Account

from .test_pages import WORDS
from .test_staff import StaffPagesTests

TEMPLATES = Path(settings.BASE_DIR) / "templates"
STATIC = Path(settings.BASE_DIR) / "static"


# --------------------------------------------------------------------------- HTML analysis
class Doc(HTMLParser):
    VOID = {"input", "br", "img", "meta", "link", "hr", "source", "area", "base", "col", "wbr"}

    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.ids = []
        self.inline_scripts = 0
        self.style_tags = 0
        self.style_attrs = 0
        self.on_attrs = []
        self.inputs = []          # (attrs, in_label)
        self.label_for = set()
        self.forms = []           # dicts: method, action, csrf, controls
        self.primaries = []       # (tag, text)
        self.scripts_src = []
        self.hrefs = []
        self.all_attrs = []
        self._label_depth = 0
        self._form = None
        self._stack = []
        self._prim = None
        self.text = []
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.all_attrs.append((tag, a))
        if "id" in a:
            self.ids.append(a["id"])
        if "style" in a:
            self.style_attrs += 1
        for k in a:
            if k.startswith("on"):
                self.on_attrs.append((tag, k))
        if tag == "script":
            if "src" in a:
                self.scripts_src.append(a["src"])
            else:
                self.inline_scripts += 1
        if tag == "style":
            self.style_tags += 1
        if tag == "a" and "href" in a:
            self.hrefs.append(a["href"])
        if tag == "label":
            self._label_depth += 1
            if a.get("for"):
                self.label_for.add(a["for"])
        if tag in ("input", "select", "textarea"):
            self.inputs.append((tag, a, self._label_depth > 0))
        if tag == "form":
            self._form = {"method": (a.get("method") or "get").lower(), "action": a.get("action"),
                          "csrf": False, "names": [], "attrs": a}
            self.forms.append(self._form)
        if self._form is not None and tag == "input":
            if a.get("name") == "csrfmiddlewaretoken":
                self._form["csrf"] = True
            if a.get("name"):
                self._form["names"].append(a["name"])
        if self._form is not None and tag in ("select", "textarea", "button") and a.get("name"):
            self._form["names"].append(a["name"])
        classes = (a.get("class") or "").split()
        if "btn-primary" in classes and tag in ("a", "button"):
            self._prim = [tag, []]
        if tag not in self.VOID:
            self._stack.append(tag)

    def handle_endtag(self, tag):
        if tag == "label" and self._label_depth:
            self._label_depth -= 1
        if tag == "form":
            self._form = None
        if self._prim and tag == self._prim[0]:
            self.primaries.append((tag, "".join(self._prim[1]).strip()))
            self._prim = None

    def handle_data(self, data):
        self.text.append(data)
        if self._prim:
            self._prim[1].append(data)

    def unlabelled_inputs(self):
        bad = []
        for tag, a, in_label in self.inputs:
            t = (a.get("type") or "text").lower()
            if t in ("hidden", "submit", "button", "image", "reset"):
                continue
            if in_label or a.get("aria-label") or a.get("aria-labelledby"):
                continue
            if a.get("id") and a["id"] in self.label_for:
                continue
            bad.append((tag, a.get("name"), a.get("id")))
        return bad

    def duplicate_ids(self):
        return [i for i, n in Counter(self.ids).items() if n > 1]

    @property
    def visible_text(self):
        return " ".join(" ".join(self.text).split())


def html_of(response):
    return Doc(response.content.decode("utf-8"))


# --------------------------------------------------------------------------- fixtures
class SkepticBase(TestCase):
    @classmethod
    def _acct(cls, cursor, tag, name, roles, active=True):
        email = f"sk-{tag}@example.test"
        account = Account(id=uuid4(), username=email, email=email, display_name=name)
        account.set_password(cls.password)
        account.save(force_insert=True)
        cursor.execute("insert into auth.users (id, email) values (%s, %s)", [account.pk, email])
        cursor.execute(
            "insert into public.profiles (id, display_name, active) values (%s, %s, %s)",
            [account.pk, name, active],
        )
        for role in roles:
            cursor.execute(
                "insert into public.user_roles (user_id, role) values (%s, %s::public.app_role)",
                [account.pk, role],
            )
        return account

    @staticmethod
    def _group(cursor, name, today):
        cursor.execute(
            "insert into public.groups (name, level, starts_on) values (%s, 'Beginner', %s) returning id",
            [name, today],
        )
        return cursor.fetchone()[0]

    @staticmethod
    def _enrol(cursor, group_id, account):
        cursor.execute(
            "insert into public.enrollments (group_id, student_id) values (%s, %s)", [group_id, account.pk],
        )

    @classmethod
    def _due_review(cls, cursor, account):
        cursor.execute(
            """
            insert into public.learner_word_state
                (student_id, sense_id, word_version_id, stage, next_due_at, next_interval)
            select %s, v.sense_id, v.id, 0, now() - interval '1 hour', '2h'
            from public.word_versions v
            """,
            [account.pk],
        )

    @classmethod
    def setUpTestData(cls):
        cls.password = uuid4().hex
        with connection.cursor() as c:
            cls.admin = cls._acct(c, "admin", "Админ Админов", ["admin"])
            cls.manager = cls._acct(c, "manager", "Марат Менеджер", ["manager"])
            cls.teacher = cls._acct(c, "teacher", "Анна Учитель", ["teacher"])
            cls.teacher0 = cls._acct(c, "teacher0", "Тимур Безгрупп", ["teacher"])
            cls.teacher2 = cls._acct(c, "teacher2", "Тая Двегруппы", ["teacher"])
            cls.admin_teacher = cls._acct(c, "adminteacher", "Адм Учитель", ["admin", "teacher"])
            cls.mgr_teacher = cls._acct(c, "mgrteacher", "Мен Учитель", ["manager", "teacher"])
            cls.student_teacher = cls._acct(c, "studteacher", "Студ Учитель", ["student", "teacher"])
            cls.norole = cls._acct(c, "norole", "Без Ролей", [])
            cls.inactive_teacher = cls._acct(c, "inactive", "Неактивный Учитель", ["teacher"], active=False)

            cls.s_lesson = cls._acct(c, "lesson", "Аня Урок", ["student"])
            cls.s_check = cls._acct(c, "check", "Боря Проверка", ["student"])
            cls.s_debt = cls._acct(c, "debt", "Яков Должник", ["student"])
            cls.s_review = cls._acct(c, "review", "Вера Повторение", ["student"])
            cls.s_done = cls._acct(c, "done", "Гена Готово", ["student"])
            cls.s_none = cls._acct(c, "none", "Дима Нигде", ["student"])
            cls.s_lesson_rev = cls._acct(c, "lessonrev", "Егор Урок и повтор", ["student"])
            cls.s_debt_rev = cls._acct(c, "debtrev", "Жанна Долг и повтор", ["student"])
            cls.s_prio = cls._acct(c, "prio", "Зоя Приоритет", ["student"])
            cls.s_other = cls._acct(c, "other", "Иван Чужой", ["student"])
            owner = cls._acct(c, "owner", "Владелец словаря", ["admin"])

            c.execute("select (now() at time zone 'Asia/Tashkent')::date")
            (cls.today,) = c.fetchone()
            cls.ga = cls._group(c, "Группа Альфа", cls.today)
            cls.gb = cls._group(c, "Группа Бета", cls.today)
            cls.g_empty = cls._group(c, "Группа Пустая", cls.today)
            for s in (cls.s_lesson, cls.s_check, cls.s_debt, cls.s_review, cls.s_done,
                      cls.s_lesson_rev, cls.s_debt_rev, cls.s_prio):
                cls._enrol(c, cls.ga, s)
            cls._enrol(c, cls.gb, cls.s_other)
            for t, g in ((cls.teacher, cls.ga), (cls.teacher2, cls.ga), (cls.teacher2, cls.gb),
                         (cls.admin_teacher, cls.ga), (cls.mgr_teacher, cls.ga),
                         (cls.student_teacher, cls.ga)):
                c.execute("insert into public.teacher_groups (teacher_id, group_id) values (%s, %s)", [t.pk, g])
            for s in (cls.s_lesson, cls.s_debt):
                c.execute("insert into public.manager_students (manager_id, student_id) values (%s, %s)",
                          [cls.manager.pk, s.pk])
            StaffPagesTests._insert_vocabulary(c, owner)
            for en in WORDS.values():  # approved one-letter variant so a near miss grades as «spelling»
                c.execute(
                    """insert into public.approved_spelling_variants (sense_id, spelling)
                       select id, %s from public.word_senses where word_key = %s""",
                    [en[:-1] + "x", f"staff-{en}"],
                )
            issue_day_one(c, cls.today)

            # debt: assignment three days old with a deadline in the past
            for s in (cls.s_debt, cls.s_debt_rev):
                c.execute(
                    """update public.assignments
                       set assigned_on = %s::date - 3, deadline_at = now() - interval '2 days'
                       where student_id = %s""",
                    [cls.today, s.pk],
                )
            # completed work
            for s in (cls.s_review, cls.s_done):
                c.execute("update public.assignments set completed_at = now() where student_id = %s", [s.pk])
            for s in (cls.s_review, cls.s_lesson_rev, cls.s_debt_rev):
                cls._due_review(c, s)

            # s_prio: a fresh lesson for today plus an overdue day-2 assignment
            c.execute("select id from public.assignments where student_id = %s", [cls.s_prio.pk])
            (today_assignment,) = c.fetchone()
            c.execute(
                """insert into public.assignments (student_id, group_id, assigned_on, study_day, deadline_at)
                   values (%s, %s, %s::date - 2, 2, now() - interval '1 day') returning id""",
                [cls.s_prio.pk, cls.ga, cls.today],
            )
            (cls.prio_old,) = c.fetchone()
            c.execute(
                """insert into public.assignment_items (assignment_id, position, word_version_id)
                   select %s, position, word_version_id from public.assignment_items where assignment_id = %s""",
                [cls.prio_old, today_assignment],
            )
            cls.prio_today = today_assignment

    def login(self, account, client=None):
        client = client or self.client
        self.assertTrue(client.login(username=account.username, password=self.password))

    def assignment_of(self, account):
        with connection.cursor() as c:
            c.execute("select id from public.assignments where student_id = %s order by assigned_on desc", [account.pk])
            return c.fetchone()[0]

    def staff_urls(self):
        gid, sid = self.ga, self.s_lesson.pk
        return {
            "teacher_overview": reverse("teacher_overview"),
            "manager_overview": reverse("manager_overview"),
            "admin_overview": reverse("admin_overview"),
            "teacher_groups": reverse("teacher_groups"),
            "teacher_oral_list": reverse("teacher_oral_list"),
            "teacher_group": reverse("teacher_group", args=[gid]),
            "teacher_student": reverse("teacher_student", args=[gid, sid]),
            "teacher_oral": reverse("teacher_oral", args=[gid, sid]),
            "manager": reverse("manager"),
            "manager_all": reverse("manager") + "?show=all",
            "manager_parents": reverse("manager_parents"),
            "admin_groups": reverse("admin_groups"),
            "admin_calendar": reverse("admin_group_calendar", args=[gid]),
            "admin_vocabulary": reverse("admin_vocabulary"),
            "admin_review": reverse("admin_review"),
        }

    ROLE_OF = {
        "teacher_overview": "teacher", "manager_overview": "manager", "admin_overview": "admin",
        "teacher_groups": "teacher", "teacher_oral_list": "teacher", "teacher_group": "teacher",
        "teacher_student": "teacher", "teacher_oral": "teacher",
        "manager": "manager", "manager_all": "manager", "manager_parents": "manager",
        "admin_groups": "admin", "admin_calendar": "admin", "admin_vocabulary": "admin", "admin_review": "admin",
    }


# --------------------------------------------------------------------------- 1. role access
class RoleAccessTests(SkepticBase):
    def test_every_staff_url_denies_wrong_role_and_students(self):
        urls = self.staff_urls()
        actors = {
            "admin": self.admin, "manager": self.manager, "teacher": self.teacher,
            "student": self.s_lesson,
        }
        for actor_role, account in actors.items():
            self.login(account)
            for key, url in urls.items():
                need = self.ROLE_OF[key]
                resp = self.client.get(url)
                with self.subTest(actor=actor_role, url=key):
                    if actor_role == need:
                        self.assertEqual(resp.status_code, 200)
                    else:
                        self.assertIn(resp.status_code, (302, 403, 404))
                        if resp.status_code == 302:
                            self.assertNotIn(urls[key], resp["Location"])
                        self.assertNotContains(resp, "Группа Альфа", status_code=resp.status_code)
            self.client.logout()

    def test_anonymous_staff_urls_redirect_to_login(self):
        for key, url in self.staff_urls().items():
            with self.subTest(url=key):
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 302)
                self.assertIn(reverse("login"), resp["Location"])

    def test_staff_posts_are_denied_to_other_roles(self):
        gid, sid = self.ga, self.s_lesson.pk
        cases = [
            ("manager_guardian_link", reverse("manager_guardian_link"), "manager", {"student_id": str(sid), "guardian_name": "X"}),
            ("teacher_oral", reverse("teacher_oral", args=[gid, sid]), "teacher", {"action": "start"}),
            ("admin_groups", reverse("admin_groups"), "admin", {"mode": "create", "name": "Z"}),
            ("admin_review", reverse("admin_review"), "admin", {"action": "settings"}),
            ("admin_vocabulary", reverse("admin_vocabulary"), "admin", {"action": "publish", "id": str(uuid4())}),
            ("admin_calendar", reverse("admin_group_calendar", args=[gid]), "admin", {"mode": "settings"}),
        ]
        actors = {"admin": self.admin, "manager": self.manager, "teacher": self.teacher, "student": self.s_lesson}
        for name, url, need, payload in cases:
            for role, account in actors.items():
                if role == need:
                    continue
                self.login(account)
                with self.subTest(post=name, actor=role):
                    self.assertIn(self.client.post(url, payload).status_code, (302, 403, 404))
                self.client.logout()

    def test_students_never_see_staff_nav_or_staff_links(self):
        self.login(self.s_lesson)
        for url in (reverse("today"), reverse("password")):
            html = self.client.get(url).content.decode()
            with self.subTest(url=url):
                self.assertNotIn('aria-label="Разделы"', html)
                for k, u in self.staff_urls().items():
                    path = u.split("?")[0]
                    if path != "/":
                        self.assertNotIn(f'href="{path}"', html)

    def test_root_redirect_per_role(self):
        today = reverse("today")
        expect = {
            self.admin: reverse("admin_overview"),
            self.manager: reverse("manager_overview"),
            self.teacher: reverse("teacher_overview"),
            self.teacher2: reverse("teacher_overview"),
            self.teacher0: reverse("teacher_overview"),
            self.admin_teacher: reverse("admin_overview"),
            self.mgr_teacher: reverse("manager_overview"),
        }
        for account, target in expect.items():
            self.login(account)
            with self.subTest(account=account.username):
                resp = self.client.get(today)
                self.assertEqual(resp.status_code, 302)
                self.assertEqual(resp["Location"], target)
            self.client.logout()

    def test_teacher_with_zero_groups_does_not_500_anywhere(self):
        self.login(self.teacher0)
        for name in ("teacher_groups", "teacher_oral_list"):
            with self.subTest(page=name):
                resp = self.client.get(reverse(name))
                self.assertEqual(resp.status_code, 200)
        resp = self.client.get(reverse("today"), follow=True)
        self.assertEqual(resp.status_code, 200)
        for url in (reverse("manager"), reverse("admin_groups")):
            self.assertEqual(self.client.get(url).status_code, 404)

    def test_teacher_zero_groups_pages_have_an_empty_state(self):
        self.login(self.teacher0)
        for name in ("teacher_groups", "teacher_oral_list"):
            d = html_of(self.client.get(reverse(name)))
            with self.subTest(page=name):
                self.assertIn(d.visible_text.count("Группа"), range(0, 50))
                self.assertRegex(d.visible_text, r"назначен", "teacher without groups should be told groups are not assigned")

    def test_student_plus_teacher_lands_on_student_today(self):
        self.login(self.student_teacher)
        resp = self.client.get(reverse("today"))
        self.assertEqual(resp.status_code, 200)

    def test_user_without_roles_or_inactive_profile_cannot_sign_in_and_pages_redirect(self):
        for account in (self.norole, self.inactive_teacher):
            with self.subTest(account=account.username):
                self.assertFalse(self.client.login(username=account.username, password=self.password))
                for url in (reverse("today"), reverse("teacher_groups"), reverse("teacher_oral_list")):
                    resp = self.client.get(url)
                    self.assertEqual(resp.status_code, 302)
                    self.assertIn(reverse("login"), resp["Location"])

    def test_role_then_deactivated_profile_is_logged_out_not_500(self):
        self.login(self.teacher)
        with connection.cursor() as c:
            c.execute("update public.profiles set active = false where id = %s", [self.teacher.pk])
        for url in (reverse("today"), reverse("teacher_groups"), reverse("teacher_oral_list")):
            with self.subTest(url=url):
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 302)
                self.assertIn(reverse("login"), resp["Location"])

    def test_role_removed_while_signed_in_is_not_500(self):
        self.login(self.teacher)
        with connection.cursor() as c:
            c.execute("delete from public.user_roles where user_id = %s", [self.teacher.pk])
        for url in (reverse("today"), reverse("teacher_groups"), reverse("teacher_oral_list")):
            with self.subTest(url=url):
                self.assertLess(self.client.get(url).status_code, 500)

    def test_multi_role_nav_has_exactly_union_of_sections_and_active_marker(self):
        self.login(self.mgr_teacher)
        resp = self.client.get(reverse("teacher_oral_list"))
        nav = resp.context["staff_nav"]
        self.assertEqual([i["label"] for i in nav], ["Обзор", "Должники", "Родители", "Обзор", "Группы", "Ученики", "Устные проверки"])
        self.assertEqual([i["label"] for i in nav if i["active"]], ["Устные проверки"])
        resp = self.client.get(reverse("teacher_oral", args=[self.ga, self.s_lesson.pk]))
        self.assertEqual([i["label"] for i in resp.context["staff_nav"] if i["active"]], ["Устные проверки"])
        resp = self.client.get(reverse("teacher_student", args=[self.ga, self.s_lesson.pk]))
        self.assertEqual([i["label"] for i in resp.context["staff_nav"] if i["active"]], ["Группы"])
        resp = self.client.get(reverse("manager_parents"))
        self.assertEqual([i["label"] for i in resp.context["staff_nav"] if i["active"]], ["Родители"])
        resp = self.client.get(reverse("manager") + "?show=debts")
        self.assertEqual([i["label"] for i in resp.context["staff_nav"] if i["active"]], ["Должники"])

    def test_admin_nav_marks_calendar_as_groups(self):
        self.login(self.admin)
        resp = self.client.get(reverse("admin_group_calendar", args=[self.ga]))
        self.assertEqual([i["label"] for i in resp.context["staff_nav"] if i["active"]], ["Группы"])

    def test_exactly_one_nav_item_active_on_each_staff_page(self):
        for account, keys in (
            (self.teacher, ["teacher_overview", "teacher_groups", "teacher_oral_list", "teacher_group", "teacher_student", "teacher_oral"]),
            (self.manager, ["manager_overview", "manager", "manager_all", "manager_parents"]),
            (self.admin, ["admin_overview", "admin_groups", "admin_calendar", "admin_vocabulary", "admin_review"]),
        ):
            self.login(account)
            for key in keys:
                with self.subTest(page=key):
                    resp = self.client.get(self.staff_urls()[key])
                    self.assertEqual(sum(1 for i in resp.context["staff_nav"] if i["active"]), 1)
            self.client.logout()


# --------------------------------------------------------------------------- 3. student flows
class StudentTodayPriorityTests(SkepticBase):
    def today_ctx(self, account):
        self.login(account)
        resp = self.client.get(reverse("today"))
        self.assertEqual(resp.status_code, 200)
        return resp

    def test_lesson_is_main(self):
        resp = self.today_ctx(self.s_lesson)
        self.assertEqual(resp.context["main_task"]["kind"], "lesson")
        self.assertEqual(resp.context["more_tasks"], [])
        self.assertContains(resp, ">Учить слова</a>")

    def test_debt_is_main_when_no_lesson(self):
        resp = self.today_ctx(self.s_debt)
        self.assertEqual(resp.context["main_task"]["kind"], "debt")
        self.assertContains(resp, "Просрочено")

    def test_review_is_main_when_only_review_due(self):
        resp = self.today_ctx(self.s_review)
        self.assertEqual(resp.context["main_task"]["kind"], "review")
        self.assertContains(resp, ">Начать повторение</button>")

    def test_review_main_block_is_reachable_by_review_anchor(self):
        # review_start() and the review session close link redirect to /#review.
        resp = self.today_ctx(self.s_review)
        d = html_of(resp)
        self.assertIn("review", d.ids, "main block for review has no id=review; '/#review' lands nowhere")

    def test_lesson_beats_review_and_review_goes_to_rest(self):
        resp = self.today_ctx(self.s_lesson_rev)
        self.assertEqual(resp.context["main_task"]["kind"], "lesson")
        self.assertEqual([t["kind"] for t in resp.context["more_tasks"]], ["review"])

    def test_debt_beats_review(self):
        resp = self.today_ctx(self.s_debt_rev)
        self.assertEqual(resp.context["main_task"]["kind"], "debt")
        self.assertEqual([t["kind"] for t in resp.context["more_tasks"]], ["review"])

    def test_unfinished_check_beats_todays_lesson(self):
        self.login(self.s_prio)
        # The overdue assignment gets an unfinished check.
        check_url = reverse("check", args=[self.prio_old])
        self.client.post(check_url, {"step": "start", "question": 0})
        resp = self.client.get(reverse("today"))
        main = resp.context["main_task"]
        self.assertEqual(main["kind"], "check")
        self.assertEqual(str(main["item"]["id"]), str(self.prio_old))
        self.assertContains(resp, "Продолжить проверку")
        # today's lesson remains reachable as a row.
        self.assertContains(resp, reverse("study", args=[self.prio_today]))

    def test_todays_lesson_beats_older_debt(self):
        self.login(self.s_prio)
        resp = self.client.get(reverse("today"))
        self.assertEqual(resp.context["main_task"]["kind"], "lesson")
        self.assertEqual(str(resp.context["main_task"]["item"]["id"]), str(self.prio_today))
        self.assertEqual([t["kind"] for t in resp.context["more_tasks"]], ["debt"])

    def test_empty_state_everything_done(self):
        resp = self.today_ctx(self.s_done)
        self.assertIsNone(resp.context["main_task"])
        self.assertContains(resp, "На сегодня всё выполнено")

    def test_empty_state_no_assignments_at_all(self):
        resp = self.today_ctx(self.s_none)
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(resp.context["main_task"])

    def test_main_block_not_duplicated_in_rest(self):
        resp = self.today_ctx(self.s_prio)
        main_id = str(resp.context["main_task"]["item"]["id"])
        for t in resp.context["more_tasks"]:
            if t["item"]:
                self.assertNotEqual(str(t["item"]["id"]), main_id)

    def test_exactly_one_primary_button_on_today(self):
        for account in (self.s_lesson, self.s_debt, self.s_review, self.s_lesson_rev, self.s_debt_rev,
                        self.s_done, self.s_none, self.s_prio):
            self.login(account)
            d = html_of(self.client.get(reverse("today")))
            with self.subTest(account=account.display_name):
                self.assertLessEqual(len(d.primaries), 1, d.primaries)
            self.client.logout()


class StudentSessionFlowTests(SkepticBase):
    def drive(self, url, plan, *, round_number=False):
        """Run a session page loop. plan: list of 'right'|'wrong'|'skip'|'near'. Returns verdicts."""
        plan = list(plan)
        verdicts = []
        idx = 0
        for _ in range(120):
            resp = self.client.get(url)
            if resp.status_code == 302:
                return verdicts, resp
            self.assertEqual(resp.status_code, 200, resp.content[:300])
            phase = resp.context["phase"]
            state = resp.context["state"]
            base = {"question": state.get("question", 0)}
            if round_number:
                base["round_number"] = resp.context.get("round_number", 0)
            if phase == "ready":
                self.client.post(url, {**base, "step": "start", "question": 0})
            elif phase in ("question", "correction_question"):
                expected = WORDS[state["prompt"]]
                # The shuffled deck includes "map". SQL grades a one-letter
                # miss as spelling only for words of at least five letters.
                if idx < len(plan) - 1 and plan[idx] == "near" and len(expected) < 5:
                    plan[idx], plan[idx + 1] = plan[idx + 1], plan[idx]
                tries = state.get("attempts") or 0
                if tries:
                    idx -= 1  # the same word again: keep failing it until the answer is shown
                mode = plan[idx] if idx < len(plan) else "right"
                idx += 1
                wstep = resp.context["write_step"]
                if mode == "skip":
                    self.client.post(url, {**base, "step": resp.context["skip_step"]})
                else:
                    answer = {"right": expected, "wrong": "zzzz" + "z" * tries,
                              "near": expected[:-1] + ("x" if expected[-1] != "x" else "y") * (1 + tries)}[mode]
                    self.client.post(url, {**base, "step": wstep, "answer": answer})
            elif phase == "pronunciation":
                self.client.post(url, {**base, "step": "unavailable"})
            elif phase in ("feedback", "correction_feedback"):
                verdicts.append(state.get("verdict"))
                self.client.post(url, {**base, "step": resp.context["next_step"]})
            elif phase == "retake_ready":
                self.client.post(url, {**base, "step": "start_retake", "question": 0})
            elif phase == "result":
                return verdicts, resp
            else:
                self.fail(f"unknown phase {phase}")
        self.fail("session did not finish")

    def test_study_page_has_check_link_and_words(self):
        self.login(self.s_lesson)
        aid = self.assignment_of(self.s_lesson)
        resp = self.client.get(reverse("study", args=[aid]))
        self.assertEqual(resp.status_code, 200)
        for en in WORDS.values():
            self.assertContains(resp, en)
        self.assertContains(resp, "Слова изучены, к проверке")
        d = html_of(resp)
        self.assertLessEqual(len(d.primaries), 1, d.primaries)

    def test_check_all_modes_then_followup_then_today_updates(self):
        self.login(self.s_check)
        aid = self.assignment_of(self.s_check)
        url = reverse("check", args=[aid])
        plan = ["right", "right", "wrong", "skip", "near", "right", "wrong", "right", "right", "right"]
        verdicts, last = self.drive(url, plan)
        # the 'Не знаю' and wrong answers are 'incorrect', near miss is 'spelling'
        self.assertEqual(verdicts.count("correct"), 6, verdicts)
        self.assertIn("spelling", verdicts)
        self.assertEqual(sum(1 for v in verdicts if v not in ("correct", "spelling")), 3, verdicts)
        resp = self.client.get(url)
        self.assertEqual(resp.context["phase"], "result")
        self.assertContains(resp, "Разобрать ошибки")
        self.assertContains(resp, "Порог не набран")
        # missed words are listed in result
        self.assertContains(resp, 'class="missed-row"', count=resp.content.decode().count('class="missed-row"'))
        # 'today' now offers followup as main task
        today = self.client.get(reverse("today"))
        self.assertEqual(today.context["main_task"]["kind"], "debt")
        self.assertContains(today, reverse("followup", args=[aid]))
        # followup: correction + retake with all-right
        furl = reverse("followup", args=[aid])
        resp = self.client.get(furl)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["phase"], "result")
        self.client.post(furl, {"step": "start_correction", "round_number": resp.context["round_number"], "question": 0})
        v2, last = self.drive(furl, ["right"] * 20, round_number=True)
        self.assertEqual(last.context["phase"], "result")
        self.assertTrue(last.context["state"]["passed"], last.context["state"])
        self.assertContains(last, "Задание выполнено")

    def test_followup_pages_have_one_primary_and_no_header_nav(self):
        self.login(self.s_check)
        aid = self.assignment_of(self.s_check)
        url = reverse("check", args=[aid])
        d = html_of(self.client.get(url))
        self.assertEqual(len(d.primaries), 1)
        self.assertNotIn("main-nav", d.visible_text)
        self.client.post(url, {"step": "start", "question": 0})
        d = html_of(self.client.get(url))
        self.assertEqual(len(d.primaries), 1, d.primaries)
        self.assertEqual(d.duplicate_ids(), [])
        self.assertEqual(d.unlabelled_inputs(), [])

    def test_review_session_flow(self):
        self.login(self.s_review)
        resp = self.client.post(reverse("review"))
        self.assertEqual(resp.status_code, 302)
        url = resp["Location"]
        verdicts, last = self.drive(url, ["right", "wrong", "skip", "near"] + ["right"] * 20)
        self.assertEqual(last.context["phase"], "result")
        self.assertContains(last, "Повторение завершено")
        self.assertContains(last, reverse("today") + "#review")
        # review is no longer due -> everything done
        today = self.client.get(reverse("today"))
        self.assertIsNone(today.context["main_task"])
        # '#review' target must exist on the page the close link leads to
        # (nothing due: acceptable); but the active-session case below must have it.

    def test_review_start_get_with_active_session_continues_it(self):
        self.login(self.s_review)
        resp = self.client.post(reverse("review"))
        session_url = resp["Location"]
        self.assertEqual(self.client.get(reverse("review")).status_code, 302)
        self.assertEqual(self.client.get(reverse("review"))["Location"], session_url)
        today = self.client.get(reverse("today"))
        self.assertContains(today, ">Продолжить</a>")
        self.assertContains(today, session_url)

    def test_session_pages_show_exit_and_counter(self):
        self.login(self.s_check)
        aid = self.assignment_of(self.s_check)
        url = reverse("check", args=[aid])
        self.client.post(url, {"step": "start", "question": 0})
        resp = self.client.get(url)
        d = html_of(resp)
        self.assertContains(resp, "Выйти")
        self.assertContains(resp, "1 / 10")
        self.assertIn("progress", [t for t, _ in d.all_attrs])
        self.assertNotContains(resp, 'aria-label="Разделы"')
        self.assertContains(resp, "Не знаю")

    def test_first_submit_is_answer_not_dont_know(self):
        self.login(self.s_check)
        aid = self.assignment_of(self.s_check)
        url = reverse("check", args=[aid])
        self.client.post(url, {"step": "start", "question": 0})
        html = self.client.get(url).content.decode()
        buttons = re.findall(r'<button[^>]*type="submit"[^>]*name="step"[^>]*value="(\w+)"', html)
        self.assertEqual(buttons[:2], ["write", "skip"])


# --------------------------------------------------------------------------- 5. csp and bans
class StaticBansTests(SkepticBase):
    def test_no_inline_script_style_or_handlers_in_any_template(self):
        offenders = []
        for p in TEMPLATES.rglob("*.html"):
            text = p.read_text(encoding="utf-8")
            text_wo_tags = re.sub(r"\{#.*?#\}", "", text, flags=re.S)
            for m in re.finditer(r"<script\b(?![^>]*\bsrc=)[^>]*>", text_wo_tags):
                offenders.append((p.name, m.group(0)))
            for m in re.finditer(r"<style\b", text_wo_tags):
                offenders.append((p.name, "<style>"))
            for m in re.finditer(r"""\sstyle\s*=""", text_wo_tags):
                offenders.append((p.name, "style="))
            for m in re.finditer(r"""\son[a-z]+\s*=""", text_wo_tags):
                offenders.append((p.name, m.group(0).strip()))
            for m in re.finditer(r"javascript:", text_wo_tags):
                offenders.append((p.name, "javascript:"))
        self.assertEqual(offenders, [])

    def test_no_serif_or_literata(self):
        bad = []
        for p in list(STATIC.glob("*.css")) + list(TEMPLATES.rglob("*.html")) + list(STATIC.glob("*.svg")) \
                + list(STATIC.glob("*.webmanifest")):
            text = p.read_text(encoding="utf-8")
            if re.search(r"literata", text, re.I):
                bad.append((p.name, "Literata"))
            for m in re.finditer(r"font-family\s*:[^;}]*", text, re.I):
                if re.search(r"(?<!sans-)\bserif\b", m.group(0), re.I) or re.search(r"Georgia|Times|Charter|Cambria", m.group(0)):
                    bad.append((p.name, m.group(0)))
            if re.search(r"font-variant-numeric\s*:[^;]*(oldstyle|onum)", text, re.I) or "'onum'" in text or '"onum"' in text:
                bad.append((p.name, "oldstyle numerals"))
        self.assertEqual(bad, [])

    def test_static_files_referenced_by_templates_exist(self):
        missing = []
        for p in TEMPLATES.rglob("*.html"):
            for ref in re.findall(r"""\{%\s*static\s+['"]([^'"]+)['"]""", p.read_text(encoding="utf-8")):
                if not (STATIC / ref).exists():
                    missing.append((p.name, ref))
        self.assertEqual(missing, [])

    def test_no_forbidden_decor_in_css(self):
        css = (STATIC / "app.css").read_text(encoding="utf-8")
        for pat in (r"gradient\(", r"backdrop-filter", r"blur\("):
            with self.subTest(pat=pat):
                self.assertIsNone(re.search(pat, css), f"DESIGN.md §5 bans {pat}")

    def test_old_stylesheets_not_referenced_anywhere(self):
        for p in list(TEMPLATES.rglob("*.html")) + [STATIC / "sw.js", STATIC / "pwa.js"]:
            text = p.read_text(encoding="utf-8")
            self.assertNotIn("staff.css", text, p.name)
            self.assertNotIn("manager.css", text, p.name)

    def test_css_classes_used_by_templates_are_defined(self):
        css = "\n".join((STATIC / n).read_text(encoding="utf-8") for n in ("app.css", "student.css"))
        defined = set(re.findall(r"\.([a-zA-Z_][\w-]*)", css))
        used = set()
        for p in TEMPLATES.rglob("*.html"):
            text = re.sub(r"\{[{%].*?[}%]\}", " ", p.read_text(encoding="utf-8"))
            for m in re.finditer(r'class="([^"]*)"', text):
                used.update(c for c in m.group(1).split() if re.fullmatch(r"[a-z][\w-]*", c))
        # classes only used as JS hooks or tone helpers generated by templates are ignored
        undefined = sorted(c for c in used - defined if not c.startswith(("tone-", "h-", "heat-", "verdict-")))
        self.assertEqual(undefined, [])


# --------------------------------------------------------------------------- page sweep
class RenderedPagesTests(SkepticBase):
    def pages(self):
        """(label, account, url) for every page we can render."""
        s = self.staff_urls()
        aid = self.assignment_of(self.s_check)
        out = [
            ("login", None, reverse("login")),
            ("password(student)", self.s_lesson, reverse("password")),
            ("password(teacher)", self.teacher, reverse("password")),
        ]
        for acct in (self.s_lesson, self.s_debt, self.s_review, self.s_lesson_rev, self.s_done, self.s_none, self.s_prio):
            out.append((f"today({acct.display_name})", acct, reverse("today")))
        out += [("study", self.s_check, reverse("study", args=[aid])),
                ("check ready", self.s_check, reverse("check", args=[aid]))]
        for key, acct in (("teacher_groups", self.teacher2), ("teacher_oral_list", self.teacher),
                          ("teacher_group", self.teacher), ("teacher_student", self.teacher),
                          ("teacher_oral", self.teacher), ("manager", self.manager), ("manager_all", self.manager),
                          ("manager_parents", self.manager), ("admin_groups", self.admin),
                          ("admin_calendar", self.admin), ("admin_vocabulary", self.admin),
                          ("admin_review", self.admin)):
            out.append((key, acct, s[key]))
        out.append(("teacher_group(filtered)", self.teacher, s["teacher_group"] + "?status=open&unit=Unit+1"))
        out.append(("admin_groups(edit)", self.admin, reverse("admin_groups") + f"?edit={self.ga}"))
        return out

    def render_all(self):
        for label, acct, url in self.pages():
            self.client.logout()
            if acct:
                self.login(acct)
            resp = self.client.get(url)
            yield label, url, resp

    def test_all_pages_render_200(self):
        for label, url, resp in self.render_all():
            with self.subTest(page=label):
                self.assertEqual(resp.status_code, 200, url)

    def test_no_duplicate_ids(self):
        for label, url, resp in self.render_all():
            with self.subTest(page=label):
                self.assertEqual(html_of(resp).duplicate_ids(), [])

    def test_every_input_has_label(self):
        for label, url, resp in self.render_all():
            with self.subTest(page=label):
                self.assertEqual(html_of(resp).unlabelled_inputs(), [])

    def test_at_most_one_primary_button_per_page(self):
        for label, url, resp in self.render_all():
            with self.subTest(page=label):
                prim = html_of(resp).primaries
                self.assertLessEqual(len(prim), 1, prim)

    def test_no_inline_script_style_handlers_in_rendered_pages(self):
        for label, url, resp in self.render_all():
            d = html_of(resp)
            with self.subTest(page=label):
                self.assertEqual((d.inline_scripts, d.style_tags, d.style_attrs, d.on_attrs), (0, 0, 0, []))

    def test_every_post_form_has_csrf_and_resolvable_action(self):
        for label, url, resp in self.render_all():
            d = html_of(resp)
            for form in d.forms:
                if form["method"] != "post":
                    continue
                with self.subTest(page=label, action=form["action"]):
                    self.assertTrue(form["csrf"], "POST form without CSRF token")
                    target = form["action"] or url
                    path = target.split("?")[0].split("#")[0]
                    resolve(path)  # raises Resolver404 on a dead endpoint

    def test_all_internal_links_resolve(self):
        for label, url, resp in self.render_all():
            d = html_of(resp)
            for href in d.hrefs:
                if not href.startswith("/") or href.startswith("//"):
                    continue
                path = href.split("?")[0].split("#")[0]
                with self.subTest(page=label, href=href):
                    resolve(path)

    def test_exactly_one_h1_and_main_landmark(self):
        for label, url, resp in self.render_all():
            html = resp.content.decode()
            with self.subTest(page=label):
                self.assertEqual(len(re.findall(r"<h1\b", html)), 1, "need exactly one <h1>")
                self.assertEqual(html.count('id="main-content"'), 1)

    def test_login_has_logo_and_only_email_password_button(self):
        self.client.logout()
        d = html_of(self.client.get(reverse("login")))
        names = [a.get("name") for _, a, _ in d.inputs]
        self.assertIn("username", names)
        self.assertIn("password", names)
        self.assertLessEqual(len(d.primaries), 1)

    def test_manifest_and_theme_color_consistent(self):
        manifest = (STATIC / "manifest.webmanifest").read_text(encoding="utf-8")
        base = (TEMPLATES / "base.html").read_text(encoding="utf-8")
        color = re.search(r'name="theme-color" content="(#\w+)"', base).group(1)
        self.assertIn(color.lower(), manifest.lower())


# --------------------------------------------------------------------------- 4. JS hooks
class JsHookTests(SkepticBase):
    def start_check(self):
        self.login(self.s_check)
        aid = self.assignment_of(self.s_check)
        url = reverse("check", args=[aid])
        self.client.post(url, {"step": "start", "question": 0})
        return aid, url

    def test_drafts_hooks_in_question_page(self):
        aid, url = self.start_check()
        html = self.client.get(url).content.decode()
        for needle in ("data-draft-form", 'data-draft-kind="check"', f'data-draft-session="{aid}"',
                       "data-draft-question=", "data-draft-write-step", "data-draft-skip-step",
                       "data-draft-status", "data-paste-hint", 'data-answer-guard="answer-paste-hint"',
                       'id="answer-paste-hint"', 'name="answer"', "drafts.js"):
            with self.subTest(hook=needle):
                self.assertIn(needle, html)
        self.assertEqual(html.count("drafts.js"), 1)

    def test_focus_hooks_in_question_page(self):
        aid, url = self.start_check()
        html = self.client.get(url).content.decode()
        self.assertEqual(html.count("session.js"), 1)
        self.assertLess(html.index("session.js"), html.index("focus.js"))
        for needle in ("data-focus-tracker", 'data-focus-kind="check"', f'data-focus-session="{aid}"',
                       "data-focus-question=", 'data-focus-phase="question"', "focus.js"):
            with self.subTest(hook=needle):
                self.assertIn(needle, html)

    def test_pronunciation_hooks_in_pronunciation_phase(self):
        aid, url = self.start_check()
        resp = self.client.get(url)
        state = resp.context["state"]
        self.client.post(url, {"step": "write", "question": state["question"], "answer": WORDS[state["prompt"]]})
        resp = self.client.get(url)
        if resp.context["phase"] != "pronunciation":
            self.skipTest("pronunciation step not offered in this fixture")
        html = resp.content.decode()
        self.assertEqual(html.count("session.js"), 1)
        self.assertLess(html.index("session.js"), html.index("pronunciation.js"))
        for needle in ("data-pronunciation-step", "data-endpoint", "data-pronunciation-field",
                       "data-pronunciation-status", "data-pronunciation-audio-wrap",
                       "data-pronunciation-attempts", "data-pronunciation-record",
                       "data-pronunciation-record-label", "data-pronunciation-icon-mic",
                       "data-pronunciation-icon-stop", "data-pronunciation-retry",
                       "data-pronunciation-fallback", "pronunciation.js", "data-focus-tracker"):
            with self.subTest(hook=needle):
                self.assertIn(needle, html)

    def test_logout_form_hook_in_header_for_every_role(self):
        for acct in (self.s_lesson, self.teacher, self.manager, self.admin):
            self.client.logout()
            self.login(acct)
            html = self.client.get(reverse("password")).content.decode()
            with self.subTest(account=acct.username):
                self.assertIn("data-logout-form", html)
                self.assertIn("pwa.js", html)

    def test_pwa_logout_hook_missing_on_focus_pages_is_ok_but_exit_exists(self):
        aid, url = self.start_check()
        html = self.client.get(url).content.decode()
        self.assertIn("focus-exit", html)

    def test_every_data_hook_used_by_js_exists_in_some_template(self):
        hooks = set()
        for js in ("pronunciation.js", "focus.js", "drafts.js", "pwa.js"):
            text = (STATIC / js).read_text(encoding="utf-8")
            hooks.update(re.findall(r'\[(data-[\w-]+)', text))
            hooks.update(re.findall(r'getAttribute\("(data-[\w-]+)"\)', text))
        alltpl = " ".join(p.read_text(encoding="utf-8") for p in TEMPLATES.rglob("*.html"))
        runtime_only = {"data-answer-guard-bound", "data-cache-cleared"}  # set by JS itself
        self.assertEqual(sorted(h for h in hooks - runtime_only if h not in alltpl), [])


# --------------------------------------------------------------------------- 6. manager / teacher lists
class ManagerTests(SkepticBase):
    def test_default_shows_everyone_and_debts_tab_hides_non_debtors(self):
        self.login(self.manager)
        page = self.client.get(reverse("manager"))
        self.assertContains(page, self.s_debt.display_name)
        self.assertContains(page, self.s_lesson.display_name)
        self.assertNotContains(page, self.s_other.display_name)
        debts = self.client.get(reverse("manager") + "?show=debts")
        self.assertContains(debts, self.s_debt.display_name)
        self.assertNotContains(debts, self.s_lesson.display_name)
        self.assertEqual([s["name"] for s in debts.context["visible_students"]], [self.s_debt.display_name])

    def test_tab_links_present_and_keep_state(self):
        self.login(self.manager)
        d = html_of(self.client.get(reverse("manager") + "?from=2026-01-01&to=2026-02-01"))
        self.assertTrue(any(h.startswith("?") and "show=debts" in h and "from=2026-01-01" in h
                            for h in d.hrefs), "«С долгами» tab link must keep the period")

    def test_search_form_keeps_tab(self):
        self.login(self.manager)
        page = self.client.get(reverse("manager") + "?show=no_parent&q=Аня")
        self.assertContains(page, 'name="show" value="no_parent"')
        self.assertEqual([s["name"] for s in page.context["visible_students"]], [self.s_lesson.display_name])

    def test_legacy_all_param_is_harmless(self):
        self.login(self.manager)
        page = self.client.get(reverse("manager") + "?all=yes&filter=all")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, self.s_lesson.display_name)

    def test_old_filter_param_still_not_500(self):
        self.login(self.manager)
        for q in ("?filter=unlinked", "?filter=debt", "?filter=zzz", "?details=nope", "?student=nope"):
            with self.subTest(q=q):
                self.assertEqual(self.client.get(reverse("manager") + q).status_code, 200)

    def test_debtors_sorted_by_debt_count_desc(self):
        self.login(self.manager)
        with connection.cursor() as c:
            c.execute("insert into public.manager_students (manager_id, student_id) values (%s, %s)",
                      [self.manager.pk, self.s_debt_rev.pk])
        page = self.client.get(reverse("manager"))
        counts = [s["overdue"] + s["review_overdue"] for s in page.context["visible_students"]]
        self.assertEqual(counts, sorted(counts, reverse=True))

    def test_debtor_row_has_group_telegram_and_action(self):
        self.login(self.manager)
        page = self.client.get(reverse("manager"))
        self.assertContains(page, "Группа Альфа")
        d = html_of(page)
        self.assertIn("Telegram", d.visible_text)
        self.assertTrue(any(h.startswith("/manager/parents/") and "student=" in h for h in d.hrefs))

    def test_empty_state_when_no_debtors(self):
        with connection.cursor() as c:
            c.execute("update public.assignments set completed_at = now() where student_id = %s", [self.s_debt.pk])
        self.login(self.manager)
        page = self.client.get(reverse("manager") + "?show=debts")
        self.assertContains(page, "В этой вкладке никого нет")
        self.assertContains(page, "Показать всех")
        self.assertEqual(page.context["list_ui"]["tabs"][1]["count"], 0)

    def test_manager_without_any_students(self):
        other_mgr = None
        with connection.cursor() as c:
            other_mgr = self._acct(c, "mgr-empty", "Пустой Менеджер", ["manager"])
        self.login(other_mgr)
        for url in (reverse("manager"), reverse("manager") + "?show=debts", reverse("manager_parents")):
            self.assertEqual(self.client.get(url).status_code, 200)

    def test_parents_page_unlinked_first_and_has_link_form(self):
        self.login(self.manager)
        page = self.client.get(reverse("manager_parents"))
        self.assertContains(page, self.s_lesson.display_name)
        self.assertContains(page, self.s_debt.display_name)
        d = html_of(page)
        forms = [f for f in d.forms if f["action"] == reverse("manager_guardian_link")]
        self.assertEqual(len(forms), 1)
        self.assertEqual(set(["student_id", "guardian_name", "guardian_phone"]) - set(forms[0]["names"]), set())
        self.assertIn("История уведомлений", d.visible_text)

    def test_guardian_link_creation_then_code_shown_on_parents(self):
        self.login(self.manager)
        resp = self.client.post(reverse("manager_guardian_link"),
                                {"student_id": str(self.s_lesson.pk), "guardian_name": "Мама Ани"})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], reverse("manager_parents") + "#guardian-link")
        page = self.client.get(resp["Location"].split("#")[0])
        self.assertContains(page, "/start ")
        # now linked list shows the guardian and the existing-guardian select
        page = self.client.get(reverse("manager_parents"))
        self.assertContains(page, "Мама Ани")

    def test_old_dashboard_anchor_flash_not_lost_on_wrong_page(self):
        # A flash created on POST must not be consumed by the debtors page.
        self.login(self.manager)
        self.client.post(reverse("manager_guardian_link"), {"student_id": str(self.s_lesson.pk), "guardian_name": "Папа"})
        self.client.get(reverse("manager"))
        self.assertContains(self.client.get(reverse("manager_parents")), "/start ")

    def test_selected_student_preselected_on_parents(self):
        self.login(self.manager)
        page = self.client.get(reverse("manager_parents") + f"?student={self.s_debt.pk}")
        self.assertContains(page, f'value="{self.s_debt.pk}" selected')

    def test_report_period_preserved_in_toggle_links(self):
        self.login(self.manager)
        page = self.client.get(reverse("manager") + "?from=2026-01-01&to=2026-02-01")
        d = html_of(page)
        self.assertTrue(any("from=2026-01-01" in h and "show=debts" in h for h in d.hrefs))


class TeacherTests(SkepticBase):
    def test_attention_rows_come_first_in_context_and_html(self):
        self.login(self.teacher)
        page = self.client.get(reverse("teacher_group", args=[self.ga]))
        rows = page.context["students"]
        flags = [r["needs_attention"] for r in rows]
        self.assertEqual(flags, sorted(flags, reverse=True), "attention rows must be first")
        self.assertTrue(rows[0]["needs_attention"])
        debtors = {self.s_debt.display_name, self.s_debt_rev.display_name, self.s_prio.display_name}
        self.assertEqual({r["name"] for r in rows[:3]}, debtors)
        html = page.content.decode()
        self.assertLess(html.index(self.s_debt.display_name), html.index(self.s_lesson.display_name))
        self.assertLess(html.index(self.s_debt_rev.display_name), html.index(self.s_lesson.display_name))

    def test_period_presets_and_custom_form_exist(self):
        self.login(self.teacher)
        d = html_of(self.client.get(reverse("teacher_group", args=[self.ga])))
        form = [f for f in d.forms if f["method"] == "get" and f["action"] == reverse("teacher_group", args=[self.ga])]
        self.assertEqual(len(form), 1)
        self.assertEqual({"from", "to", "learner", "unit", "status"} - set(form[0]["names"]), set())
        self.assertEqual(sum(1 for h in d.hrefs if h.startswith(f"/teacher/groups/{self.ga}/?from=")), 3)

    def test_student_card_four_numbers_and_details_collapsed(self):
        self.login(self.teacher)
        page = self.client.get(reverse("teacher_student", args=[self.ga, self.s_debt.pk]))
        self.assertIsNotNone(page.context["stats_row"])
        html = page.content.decode()
        for t in ("Выполнено", "Долги", "Точность", "Повторение", "Проблемные слова", "Календарь заданий",
                  "Ближайшие повторения", "Активность и прерывания", "История попыток"):
            self.assertIn(t, html)
        self.assertNotRegex(html, r"<details[^>]*\bopen\b")

    def test_student_card_links_to_oral(self):
        self.login(self.teacher)
        page = self.client.get(reverse("teacher_student", args=[self.ga, self.s_lesson.pk]))
        self.assertContains(page, reverse("teacher_oral", args=[self.ga, self.s_lesson.pk]))

    def test_student_card_keeps_filters_in_back_link(self):
        self.login(self.teacher)
        url = reverse("teacher_student", args=[self.ga, self.s_lesson.pk]) + "?from=2026-01-01&to=2026-02-01&status=open"
        page = self.client.get(url)
        self.assertContains(page, "from=2026-01-01")

    def test_oral_full_flow_start_and_finish_results_notes_visible(self):
        self.login(self.teacher)
        url = reverse("teacher_oral", args=[self.ga, self.s_lesson.pk])
        page = self.client.get(url)
        self.assertContains(page, "Сформировать набор слов")
        resp = self.client.post(url, {"action": "start"})
        self.assertEqual(resp.status_code, 302)
        page = self.client.get(resp["Location"])
        self.assertEqual(page.status_code, 200)
        items = page.context["check_items"]
        self.assertTrue(items)
        d = html_of(page)
        finish = [f for f in d.forms if "check_id" in f["names"]]
        self.assertEqual(len(finish), 1)
        self.assertEqual(len(d.primaries), 1, d.primaries)
        payload = {"action": "finish", "check_id": str(page.context["check"]["id"])}
        for it in items:
            payload[f"result-{it['position']}"] = "correct"
            payload[f"note-{it['position']}"] = f"заметка-{it['position']}"
        done = self.client.post(url, payload, follow=True)
        self.assertEqual(done.status_code, 200)
        self.assertContains(done, "Результаты устной проверки сохранены")
        self.assertContains(done, "заметка-1")
        self.assertContains(done, "из 10 верно" if len(items) == 10 else "верно")
        # history is reachable
        self.assertContains(done, "История")

    def test_oral_list_recommended_first_then_everyone_and_links(self):
        self.login(self.teacher)
        page = self.client.get(reverse("teacher_oral_list"))
        for s in (self.s_lesson, self.s_debt):
            self.assertContains(page, reverse("teacher_oral", args=[self.ga, s.pk]))
        self.assertNotContains(page, self.s_other.display_name)
        d = html_of(page)
        self.assertLessEqual(len(d.primaries), 1)

    def test_oral_list_two_groups_teacher(self):
        self.login(self.teacher2)
        page = self.client.get(reverse("teacher_oral_list"))
        self.assertContains(page, self.s_other.display_name)
        self.assertContains(page, self.s_lesson.display_name)

    def test_teacher_groups_page_links_each_group(self):
        self.login(self.teacher2)
        page = self.client.get(reverse("teacher_groups"))
        for g in (self.ga, self.gb):
            self.assertContains(page, reverse("teacher_group", args=[g]))

    def test_old_group_report_params_still_work(self):
        self.login(self.teacher)
        for q in ("?from=bad", "?learner=zzz", "?status=zzz", "?unit=" + "x" * 500):
            with self.subTest(q=q):
                self.assertEqual(self.client.get(reverse("teacher_group", args=[self.ga]) + q).status_code, 200)

    def test_group_without_students_empty_state(self):
        with connection.cursor() as c:
            c.execute("insert into public.teacher_groups (teacher_id, group_id) values (%s, %s)",
                      [self.teacher.pk, self.g_empty])
        self.login(self.teacher)
        page = self.client.get(reverse("teacher_group", args=[self.g_empty]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "данных нет")

    def test_teacher_group_back_link_text(self):
        self.login(self.teacher)
        page = self.client.get(reverse("teacher_student", args=[self.ga, self.s_lesson.pk]))
        self.assertContains(page, "← Группа Альфа")


# --------------------------------------------------------------------------- 2. admin nothing lost
class AdminNothingLostTests(SkepticBase):
    def forms(self, url, **kw):
        self.login(self.admin)
        return html_of(self.client.get(url, **kw))

    def test_groups_page_has_create_form_edit_and_calendar_links(self):
        d = self.forms(reverse("admin_groups"))
        form = [f for f in d.forms if f["method"] == "post" and f["action"] != "/logout/"]
        self.assertEqual(len(form), 1)
        self.assertEqual({"id", "mode", "name", "level", "start", "teacher", "manager", "students"} - set(form[0]["names"]), set())
        self.assertIn(f"/admin/groups/{self.ga}/calendar/", " ".join(d.hrefs))
        self.assertIn(f"/admin/groups/?edit={self.ga}", " ".join(d.hrefs))
        self.assertIn("Новая группа", d.visible_text)

    def test_edit_mode_prefills_and_has_cancel(self):
        page = self.client.get(reverse("admin_groups"))  # not logged in -> ignored
        self.login(self.admin)
        page = self.client.get(reverse("admin_groups") + f"?edit={self.ga}")
        self.assertContains(page, "Группа Альфа")
        self.assertContains(page, "Отмена")
        self.assertContains(page, 'value="update"')

    def test_calendar_forms_settings_pause_cancel(self):
        self.login(self.admin)
        url = reverse("admin_group_calendar", args=[self.ga])
        d = html_of(self.client.get(url))
        modes = []
        for f in d.forms:
            if f["method"] == "post":
                self.assertTrue(f["csrf"])
        self.assertIn("Сохранить настройки", d.visible_text)
        self.assertIn("Добавить паузу", d.visible_text)
        # create a pause and make sure «Отменить паузу» appears and works
        resp = self.client.post(url, {"mode": "pause", "from": str(self.today), "first": str(self.today + timedelta(days=10)),
                                      "last": str(self.today + timedelta(days=10)), "reason": "Праздник"})
        self.assertIn(resp.status_code, (200, 302))
        page = self.client.get(url)
        self.assertContains(page, "Праздник")
        self.assertContains(page, "Отменить паузу")
        with connection.cursor() as c:
            c.execute("select id from public.group_pauses where group_id = %s", [self.ga])
            pause_id = c.fetchone()[0]
        resp = self.client.post(url, {"mode": "cancel", "from": str(self.today), "pause": str(pause_id)})
        self.assertIn(resp.status_code, (200, 302))
        self.assertNotContains(self.client.get(url), "Отменить паузу")

    def test_calendar_back_link_to_groups_and_preview_form(self):
        d = self.forms(reverse("admin_group_calendar", args=[self.ga]))
        self.assertTrue(any(h.startswith("/admin/groups") for h in d.hrefs))
        self.assertTrue(any(f["method"] == "get" for f in d.forms), "date preview GET form missing")

    def test_vocabulary_upload_preview_confirm_and_errors_first(self):
        from .test_admin import AdminPagesTests
        self.login(self.admin)
        url = reverse("admin_vocabulary")
        d = html_of(self.client.get(url))
        up = [f for f in d.forms if f["method"] == "post" and f["action"] != "/logout/"]
        self.assertEqual(len(up), 1)
        self.assertEqual(up[0]["attrs"].get("enctype"), "multipart/form-data")
        self.assertEqual(len(d.primaries), 1)
        rows = [["Beginner", "Unit 9", 9, "kiwi", "киви", "noun", "", "", "", "", "", "", "kiwi", "kiwi-primary", ""]]
        upload = AdminPagesTests._upload(None, "v.xlsx", AdminPagesTests._xlsx_bytes(rows))
        page = self.client.post(url, {"action": "preview", "file": upload})
        self.assertContains(page, "kiwi")
        d = html_of(page)
        publish = [f for f in d.forms if "id" in f["names"] and "action" in f["names"]]
        self.assertEqual(len(publish), 1)
        self.assertContains(page, "Подтвердить импорт")
        self.assertEqual(len(d.primaries), 1, d.primaries)
        done = self.client.post(url, {"action": "publish", "id": page.context["import_id"]})
        self.assertEqual(done.context["committed"], 1)

    def test_vocabulary_errors_do_not_offer_confirm(self):
        from openpyxl import Workbook
        from io import BytesIO
        from .test_admin import AdminPagesTests
        self.login(self.admin)
        wb = Workbook()
        wb.active.append(["Level", "Unit"])
        buf = BytesIO()
        wb.save(buf)
        page = self.client.post(reverse("admin_vocabulary"),
                                {"action": "preview", "file": AdminPagesTests._upload(None, "v.xlsx", buf.getvalue())})
        self.assertContains(page, "Ошибки в файле")
        self.assertNotContains(page, "Подтвердить импорт")

    def test_review_page_has_two_forms_with_own_buttons(self):
        d = self.forms(reverse("admin_review"))
        posts = [f for f in d.forms if f["method"] == "post" and f["action"] != "/logout/"]
        self.assertEqual(len(posts), 2)
        self.assertTrue(any("session_limit" in f["names"] for f in posts))
        self.assertTrue(any("cefr" in f["names"] or "level" in f["names"] for f in posts))
        self.assertLessEqual(len(d.primaries), 1, "two forms with filled buttons: only one primary allowed")

    def test_review_mapping_save_works(self):
        self.login(self.admin)
        page = self.client.get(reverse("admin_review"))
        d = html_of(page)
        mapping = [f for f in d.forms if "cefr" in f["names"]][0]
        payload = {"action": "mapping"}
        levels = [a.get("value") for t, a, _ in d.inputs if a.get("name") == "level"]
        self.assertTrue(levels or True)
        resp = self.client.post(reverse("admin_review"), {"action": "mapping", "level": ["Beginner"], "cefr": ["A1"]})
        self.assertIn(resp.status_code, (200, 302))

    def test_admin_pages_show_status_notice_after_save(self):
        self.login(self.admin)
        resp = self.client.post(reverse("admin_review"), {
            "action": "settings", "session_limit": "30", "short_minutes": "90", "day_two": "2",
            "day_week": "7", "day_month": "30", "day_extended": "60"}, follow=True)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'role="status"')
