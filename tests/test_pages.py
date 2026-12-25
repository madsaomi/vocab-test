from html.parser import HTMLParser
from unittest.mock import patch
from uuid import uuid4

from tests.assignment_fixtures import issue_day_one

from django.contrib.auth import SESSION_KEY
from django.db import connection
from django.test import TestCase
from django.urls import reverse

from apps.core.db import RateLimited, rpc_sync
from apps.accounts.models import Account


WORDS = {
    "путешествие": "journey",
    "остров": "island",
    "мост": "bridge",
    "рынок": "market",
    "билет": "ticket",
    "багаж": "luggage",
    "карта": "map",
    "лес": "forest",
    "река": "river",
    "облако": "cloud",
}


class AnswerFormParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.answer_forms = []
        self.form = None
        self.button_text = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form":
            self.form = {"has_answer": False, "submit_controls": []}
        elif self.form is not None:
            if tag == "input":
                if attrs.get("name") == "answer":
                    self.form["has_answer"] = True
                if attrs.get("type", "").lower() in {"submit", "image"}:
                    self.form["submit_controls"].append(
                        (attrs.get("name"), attrs.get("value"), attrs.get("value", ""))
                    )
            elif tag == "button" and attrs.get("type", "submit").lower() == "submit":
                self.button_text = []
                self.form["submit_controls"].append(
                    (attrs.get("name"), attrs.get("value"), self.button_text)
                )

    def handle_data(self, data):
        if self.button_text is not None:
            self.button_text.append(data)

    def handle_endtag(self, tag):
        if tag == "button":
            self.button_text = None
        elif tag == "form" and self.form is not None:
            if self.form["has_answer"]:
                self.answer_forms.append(self.form["submit_controls"])
            self.form = None


class StudentPagesTests(TestCase):
    @classmethod
    def create_account(cls, cursor, username, display_name, role):
        account = Account(
            id=uuid4(), username=username, email=username, display_name=display_name
        )
        account.set_password(cls.password)
        account.save(force_insert=True)
        cursor.execute(
            "insert into auth.users (id, email) values (%s, %s)",
            [account.pk, account.email],
        )
        cursor.execute(
            "insert into public.profiles (id, display_name, active) values (%s, %s, true)",
            [account.pk, display_name],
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
            cls.student = cls.create_account(
                cursor, "pages-student@example.test", "Ученик А", "student"
            )
            cls.other = cls.create_account(
                cursor, "pages-other@example.test", "Ученик Б", "student"
            )
            owner = cls.create_account(
                cursor, "pages-owner@example.test", "Администратор", "admin"
            )
            cursor.execute("select (now() at time zone 'Asia/Tashkent')::date")
            (today,) = cursor.fetchone()

            for student, group in ((cls.student, "Группа А"), (cls.other, "Группа Б")):
                cursor.execute(
                    """
                    insert into public.groups (name, level, starts_on)
                    values (%s, 'Beginner', %s)
                    returning id
                    """,
                    [group, today],
                )
                (group_id,) = cursor.fetchone()
                cursor.execute(
                    "insert into public.enrollments (group_id, student_id) values (%s, %s)",
                    [group_id, student.pk],
                )

            cursor.execute(
                """
                insert into public.vocabulary_imports
                    (owner_id, file_hash, rows, committed_at, changed_count)
                values (%s, repeat('a', 64), '[]', now() - interval '1 day', %s)
                returning id
                """,
                [owner.pk, len(WORDS)],
            )
            (import_id,) = cursor.fetchone()

            for translation, word in WORDS.items():
                word_key = f"pages-{word}"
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

            issue_day_one(cursor, today)
            cursor.execute(
                """
                select student_id, id
                from public.assignments
                where student_id in (%s, %s) and assigned_on = %s and study_day = 1
                """,
                [cls.student.pk, cls.other.pk, today],
            )
            assignments = dict(cursor.fetchall())

        cls.assignment_id = assignments[cls.student.pk]
        cls.other_assignment_id = assignments[cls.other.pk]
        cls.study_url = reverse("study", args=[cls.assignment_id])
        cls.check_url = reverse("check", args=[cls.assignment_id])
        cls.other_study_url = reverse("study", args=[cls.other_assignment_id])
        cls.other_check_url = reverse("check", args=[cls.other_assignment_id])
        cls.today_url = reverse("today")
        cls.login_url = reverse("login")

    def login(self, account=None, *, client=None):
        if account is None:
            account = self.student
        if client is None:
            client = self.client
        self.assertTrue(client.login(username=account.username, password=self.password))
        return client.session["auth_session_id"]

    def read_check(self, account, session_id, assignment_id):
        return rpc_sync(
            account.pk,
            session_id,
            "read_assignment_check",
            target=(assignment_id, "uuid"),
        )

    def start_check(self):
        response = self.client.post(self.check_url, {"step": "start", "question": 0})
        self.assertRedirects(response, self.check_url, fetch_redirect_response=False)
        page = self.client.get(self.check_url)
        self.assertContains(page, "Напишите по-английски")
        self.assertEqual(page.context["phase"], "question")
        state = page.context["state"]
        self.assertEqual(int(state["question"]), 1)
        self.assertEqual(int(state["total"]), len(WORDS))
        self.assertIn(state["prompt"], WORDS)
        self.assertContains(page, state["prompt"])
        return page

    def test_anonymous_pages_redirect_to_login(self):
        for url in (self.today_url, self.check_url):
            with self.subTest(url=url):
                self.assertRedirects(
                    self.client.get(url),
                    f"{self.login_url}?next={url}",
                    fetch_redirect_response=False,
                )

    def test_today_shows_only_the_students_assignment(self):
        self.login()
        response = self.client.get(self.today_url)
        self.assertContains(response, self.student.display_name)
        self.assertContains(response, "10 слов")
        self.assertContains(response, f'href="{self.study_url}"')
        self.assertContains(response, f'href="{self.check_url}"')
        self.assertNotContains(response, f'href="{self.other_study_url}"')
        self.assertNotContains(response, f'href="{self.other_check_url}"')

    def test_student_can_open_study_and_check_for_own_assignment(self):
        self.login()
        study = self.client.get(self.study_url)
        self.assertContains(study, "10 слов")
        for translation, word in WORDS.items():
            with self.subTest(word=word):
                self.assertContains(study, translation)
                self.assertContains(study, word)

        check = self.client.get(self.check_url)
        self.assertContains(check, "Начать проверку")
        self.assertEqual(check.context["phase"], "ready")

    def test_foreign_assignment_cannot_be_read_or_started(self):
        self.login()
        owner_client = self.client_class()
        owner_session = self.login(self.other, client=owner_client)
        before = self.read_check(self.other, owner_session, self.other_assignment_id)
        self.assertEqual(before["phase"], "ready")

        for url in (self.other_study_url, self.other_check_url):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 404)
                self.assertNotContains(response, "journey", status_code=404)

        response = self.client.post(self.other_check_url, {"step": "start", "question": 0})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            self.read_check(self.other, owner_session, self.other_assignment_id),
            before,
        )

    def test_study_post_finishes_only_own_cards(self):
        self.login()
        for url, finished in ((self.study_url, True), (self.other_study_url, False)):
            with self.subTest(url=url):
                self.assertEqual(self.client.post(url).status_code, 302)
                with connection.cursor() as cursor:
                    cursor.execute("select studied_at is not null from public.assignments where id=%s", [url.split("/")[2]])
                    self.assertEqual(cursor.fetchone()[0], finished)

    def test_first_submit_control_in_answer_form_answers_the_question(self):
        self.login()
        page = self.start_check()
        parser = AnswerFormParser()
        parser.feed(page.content.decode(page.charset))
        parser.close()
        self.assertEqual(len(parser.answer_forms), 1)
        self.assertTrue(parser.answer_forms[0])
        name, value, label = parser.answer_forms[0][0]
        self.assertEqual((name, value, "".join(label).strip()), ("step", "write", "Проверить"))

    def test_correct_written_answer_is_saved_and_shown(self):
        session_id = self.login()
        question_page = self.start_check()
        state = question_page.context["state"]
        question = state["question"]
        answer = WORDS[state["prompt"]]
        saved = self.read_check(self.student, session_id, self.assignment_id)
        self.assertEqual((saved["phase"], saved["question"]), ("question", question))

        response = self.client.post(
            self.check_url, {"step": "write", "question": question, "answer": answer}
        )
        self.assertRedirects(response, self.check_url, fetch_redirect_response=False)
        page = self.client.get(self.check_url)
        self.assertEqual(page.status_code, 200)
        phase = page.context["phase"]
        self.assertIn(phase, ("pronunciation", "feedback"))
        saved = self.read_check(self.student, session_id, self.assignment_id)
        self.assertEqual((saved["phase"], saved["question"]), (phase, question))

        if phase == "pronunciation":
            self.assertContains(page, "Продолжить без оценки произношения")
            response = self.client.post(
                self.check_url, {"step": "unavailable", "question": question}
            )
            self.assertRedirects(response, self.check_url, fetch_redirect_response=False)
            page = self.client.get(self.check_url)
            saved = self.read_check(self.student, session_id, self.assignment_id)

        self.assertContains(page, "Верно")
        self.assertContains(page, f'<dd lang="en" class="verdict-word">{answer}</dd>', html=True)
        self.assertEqual(page.context["phase"], "feedback")
        self.assertEqual((saved["phase"], saved["question"]), ("feedback", question))
        self.assertEqual((saved["verdict"], saved["expected"]), ("correct", answer))

    def test_rate_limited_check_redirects_and_displays_a_notice(self):
        session_id = self.login()
        with patch("apps.core.db.rpc_sync", side_effect=RateLimited(30)) as mocked:
            response = self.client.post(self.check_url, {"step": "start", "question": 0})

        mocked.assert_called_once_with(
            self.student.pk,
            session_id,
            "advance_assignment_check",
            target=str(self.assignment_id),
            question=0,
            step="start",
            written=None,
        )
        notice_url = f"{self.check_url}?notice=rate_limited"
        self.assertRedirects(response, notice_url, fetch_redirect_response=False)
        self.assertContains(self.client.get(notice_url), "Слишком много запросов")
        self.assertNotContains(self.client.get(self.check_url), "Слишком много запросов")
        saved = self.read_check(self.student, session_id, self.assignment_id)
        self.assertEqual(saved["phase"], "ready")

    def test_deleted_legacy_session_logs_out_on_next_request(self):
        session_id = self.login()
        django_session = self.client.session
        django_session_key = django_session.session_key
        self.assertContains(self.client.get(self.today_url), self.student.display_name)

        with connection.cursor() as cursor:
            cursor.execute("delete from auth.sessions where id = %s", [session_id])
            self.assertEqual(cursor.rowcount, 1)

        response = self.client.get(self.today_url)
        self.assertRedirects(response, self.login_url, fetch_redirect_response=False)
        self.assertFalse(django_session.exists(django_session_key))
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertNotIn("auth_session_id", self.client.session)
        self.assertRedirects(
            self.client.get(self.today_url),
            f"{self.login_url}?next={self.today_url}",
            fetch_redirect_response=False,
        )

    def test_inactive_profile_logs_out_on_next_request(self):
        session_id = self.login()
        with connection.cursor() as cursor:
            cursor.execute(
                "update public.profiles set active = false where id = %s", [self.student.pk]
            )
            self.assertEqual(cursor.rowcount, 1)

        response = self.client.get(self.today_url)
        self.assertRedirects(response, self.login_url, fetch_redirect_response=False)
        self.assertNotIn(SESSION_KEY, self.client.session)
        with connection.cursor() as cursor:
            cursor.execute("select 1 from auth.sessions where id = %s", [session_id])
            self.assertIsNone(cursor.fetchone())

    def test_expired_session_returns_json_and_logs_out_on_async_api_request(self):
        session_id = self.login(client=self.async_client)
        django_session = self.async_client.session
        django_session_key = django_session.session_key
        with connection.cursor() as cursor:
            cursor.execute(
                """
                update auth.sessions
                set not_after = now() - interval '1 minute'
                where id = %s
                """,
                [session_id],
            )
            self.assertEqual(cursor.rowcount, 1)

        from asgiref.sync import async_to_sync

        response = async_to_sync(self.async_client.get)("/api/session-probe/")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), {"error": "session_revoked"})
        self.assertFalse(django_session.exists(django_session_key))
        with connection.cursor() as cursor:
            cursor.execute("select 1 from auth.sessions where id = %s", [session_id])
            self.assertIsNone(cursor.fetchone())
