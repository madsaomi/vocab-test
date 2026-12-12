"""Skeptic tests for API v1 and Telegram (real SQL, network mocked).

Expected behaviour comes from the Next.js sources (src/app/api/**, src/server/notifications.ts),
openapi/v1.json and SPEC.md. A failing test here is a finding, not a broken test.
"""
import http.client
import json
import re
from contextlib import contextmanager
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.core.management import call_command
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.notifications import digest as notifications
from apps.core.db import rpc_sync
from apps.accounts.models import Account
from apps.notifications.telegram import BAD_CODE_TEXT, EXPIRED_CODE_TEXT, HELP_TEXT, LINKED_TEXT

PASSWORD = uuid4().hex
WEBHOOK_SECRET = "skeptic-webhook-secret"
CRON_SECRET = "skeptic-cron-secret"
UUID_RE = re.compile(r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def make_account(role, name, *, active=True, phone=None):
    email = f"skeptic-{uuid4().hex[:12]}@example.test"
    account = Account(id=uuid4(), username=email, email=email, display_name=name)
    account.set_password(PASSWORD)
    account.save(force_insert=True)
    with connection.cursor() as cursor:
        cursor.execute("insert into auth.users (id, email) values (%s, %s)", [account.pk, email])
        cursor.execute(
            "insert into public.profiles (id, display_name, active, contact_phone) "
            "values (%s, %s, %s, %s)",
            [account.pk, name, active, phone],
        )
        cursor.execute(
            "insert into public.user_roles (user_id, role) values (%s, %s::public.app_role)",
            [account.pk, role],
        )
    return account


def make_group(name, *, manager=None, teacher=None, students=(), days_ago=3):
    with connection.cursor() as cursor:
        cursor.execute(
            "insert into public.groups (name, level, starts_on, manager_id) "
            "values (%s, 'Beginner', (now() at time zone 'Asia/Tashkent')::date - %s, %s) returning id",
            [name, days_ago, manager.pk if manager else None],
        )
        (group_id,) = cursor.fetchone()
        for student in students:
            cursor.execute(
                "insert into public.enrollments (group_id, student_id) values (%s, %s)",
                [group_id, student.pk],
            )
        if teacher:
            cursor.execute(
                "insert into public.teacher_groups (teacher_id, group_id) values (%s, %s)",
                [teacher.pk, group_id],
            )
    return group_id


def db_one(sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchone()


def db_all(sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchall()


class ApiRealSqlTests(TestCase):
    """API v1 against the real RLS policies."""

    @classmethod
    def setUpTestData(cls):
        cls.student = make_account("student", "Алина Первая")
        cls.other = make_account("student", "Борис Второй")
        cls.teacher = make_account("teacher", "Анна Учитель")
        cls.manager = make_account("manager", "Марат Менеджер")
        cls.admin = make_account("admin", "Админ")
        cls.group_id = make_group("Группа А", manager=cls.manager, teacher=cls.teacher, students=[cls.student])
        cls.other_group_id = make_group("Группа Б", students=[cls.other])
        cls.outsider_teacher = make_account("teacher", "Чужой Учитель")

    def login(self, account):
        self.client.logout()
        self.assertTrue(self.client.login(username=account.username, password=PASSWORD))

    # --- student isolation -------------------------------------------------------------------
    def test_student_reads_only_own_profile(self):
        self.login(self.student)
        own = self.client.get(f"/api/profiles/{self.student.pk}")
        self.assertEqual(own.status_code, 200)
        self.assertEqual(own.json(), {"id": str(self.student.pk), "display_name": "Алина Первая"})
        foreign = self.client.get(f"/api/profiles/{self.other.pk}")
        self.assertEqual(foreign.status_code, 404)
        self.assertEqual(foreign.json(), {"error": "not_found"})
        # A staff profile must not be readable by a student either.
        self.assertEqual(self.client.get(f"/api/profiles/{self.teacher.pk}").status_code, 404)
        self.assertEqual(self.client.get(f"/api/profiles/{self.manager.pk}").status_code, 404)

    def test_student_reads_only_own_group(self):
        self.login(self.student)
        own = self.client.get(f"/api/groups/{self.group_id}")
        self.assertEqual(own.status_code, 200)
        body = own.json()
        self.assertEqual(set(body), {"id", "name", "level", "starts_on"})
        self.assertEqual(body["id"], str(self.group_id))
        self.assertRegex(body["starts_on"], DATE_RE)
        self.assertEqual(self.client.get(f"/api/groups/{self.other_group_id}").status_code, 404)

    def test_uppercase_uuid_is_accepted_like_nextjs(self):
        self.login(self.student)
        response = self.client.get(f"/api/groups/{str(self.group_id).upper()}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["id"], str(self.group_id))

    def test_student_cannot_read_teacher_report(self):
        self.login(self.student)
        response = self.client.get(f"/api/teacher/groups/{self.group_id}/report")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), {"error": "not_found"})

    def test_student_cannot_call_teacher_report_of_foreign_group_via_manager_role_trick(self):
        self.login(self.manager)
        # A manager is not a teacher: the teacher report must be denied, not 500.
        response = self.client.get(f"/api/teacher/groups/{self.group_id}/report")
        self.assertIn(response.status_code, (404,), response.content)

    # --- teacher scope -----------------------------------------------------------------------
    def test_teacher_sees_own_students_and_groups_only(self):
        self.login(self.teacher)
        self.assertEqual(self.client.get(f"/api/profiles/{self.student.pk}").status_code, 200)
        self.assertEqual(self.client.get(f"/api/profiles/{self.other.pk}").status_code, 404)
        self.assertEqual(self.client.get(f"/api/groups/{self.group_id}").status_code, 200)
        self.assertEqual(self.client.get(f"/api/groups/{self.other_group_id}").status_code, 404)

    def test_teacher_report_foreign_group_is_404_and_own_matches_openapi(self):
        self.login(self.outsider_teacher)
        self.assertEqual(
            self.client.get(f"/api/teacher/groups/{self.group_id}/report").status_code, 404,
        )
        self.login(self.teacher)
        response = self.client.get(f"/api/teacher/groups/{self.group_id}/report")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.headers["Cache-Control"], "private, no-store")
        body = response.json()
        self.assertEqual(
            set(body), {"group", "from_day", "to_day", "units", "roster", "students"},
        )
        self.assertEqual(set(body["group"]), {"id", "name", "level"})
        self.assertRegex(body["from_day"], DATE_RE)
        self.assertRegex(body["to_day"], DATE_RE)
        self.assertEqual([row["id"] for row in body["roster"]], [str(self.student.pk)])
        self.assertEqual(set(body["roster"][0]), {"id", "name"})
        for student in body["students"]:
            self.assertEqual(student["id"], str(self.student.pk))
            self.assertEqual(len(student), 23, student)

    def test_teacher_report_learner_from_another_group_does_not_leak(self):
        self.login(self.teacher)
        response = self.client.get(
            f"/api/teacher/groups/{self.group_id}/report", {"learner": str(self.other.pk)},
        )
        if response.status_code == 200:
            self.assertEqual(response.json()["students"], [])
            self.assertNotIn(str(self.other.pk), response.content.decode())
        else:
            self.assertIn(response.status_code, (400, 404))

    def test_teacher_report_filter_validation_matches_nextjs(self):
        self.login(self.teacher)
        base = f"/api/teacher/groups/{self.group_id}/report"
        bad = [
            {"from": "2026-12-10", "to": "2026-12-01"},
            {"from": "2026-02-30", "to": "2026-03-10"},
            {"from": "2026-1-1"},
            {"to": "10.12.2026"},
            {"to": "0000-01-01"},
            {"learner": "not-a-uuid"},
            {"status": "bogus"},
        ]
        for params in bad:
            with self.subTest(params=params):
                response = self.client.get(base, params)
                self.assertEqual(response.status_code, 400, response.content)
                self.assertEqual(response.json(), {"error": "invalid_filters"})
        for params in ({"status": "open"}, {"status": "overdue"}, {"status": "completed"}, {"unit": "Unit 9"}):
            with self.subTest(params=params):
                self.assertEqual(self.client.get(base, params).status_code, 200)

    def test_teacher_report_bad_group_id_is_400_not_500(self):
        self.login(self.teacher)
        for bad in ("123", "zzzzzzzz-zzzz-zzzz-zzzz-zzzzzzzzzzzz", str(uuid4()) + "x"):
            with self.subTest(bad=bad):
                response = self.client.get(f"/api/teacher/groups/{bad}/report")
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json(), {"error": "invalid_filters"})

    def test_teacher_report_huge_period_does_not_500(self):
        self.login(self.teacher)
        response = self.client.get(
            f"/api/teacher/groups/{self.group_id}/report", {"from": "0001-01-01", "to": "9999-12-31"},
        )
        self.assertLess(response.status_code, 500, response.content[:200])

    # --- manager / admin ---------------------------------------------------------------------
    def test_manager_sees_only_managed_group_and_students(self):
        self.login(self.manager)
        self.assertEqual(self.client.get(f"/api/profiles/{self.student.pk}").status_code, 200)
        self.assertEqual(self.client.get(f"/api/profiles/{self.other.pk}").status_code, 404)
        self.assertEqual(self.client.get(f"/api/groups/{self.other_group_id}").status_code, 404)

    def test_me_returns_multiple_roles_and_contract_shape(self):
        extra = make_account("teacher", "Двойная Роль")
        with connection.cursor() as cursor:
            cursor.execute(
                "insert into public.user_roles (user_id, role) values (%s, 'manager')", [extra.pk],
            )
        self.login(extra)
        response = self.client.get("/api/me")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(set(body), {"id", "display_name", "roles"})
        self.assertEqual(sorted(body["roles"]), ["manager", "teacher"])
        self.assertEqual(body["id"], str(extra.pk))

    def test_me_for_each_role(self):
        for account, role in ((self.student, "student"), (self.teacher, "teacher"),
                              (self.manager, "manager"), (self.admin, "admin")):
            with self.subTest(role=role):
                self.login(account)
                self.assertEqual(self.client.get("/api/me").json()["roles"], [role])

    def test_today_forbidden_for_non_student_and_ok_for_student(self):
        self.login(self.teacher)
        response = self.client.get("/api/me/today")
        self.assertEqual(response.status_code, 403, response.content)
        self.assertEqual(response.json(), {"error": "daily_work_unavailable"})
        self.login(self.student)
        response = self.client.get("/api/me/today")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(set(response.json()), {"today", "assignments"})

    # --- sessions of other students ----------------------------------------------------------
    def test_session_answers_and_finish_for_foreign_or_missing_session(self):
        self.login(self.student)
        target = uuid4()
        answers = self.client.post(
            f"/api/sessions/{target}/answers",
            {"client_event_id": "e1", "question": 1, "answer": "x"},
            content_type="application/json",
        )
        self.assertIn(answers.status_code, (403, 409), answers.content)
        finish = self.client.post(f"/api/sessions/{target}/finish", {}, content_type="application/json")
        self.assertIn(finish.status_code, (403, 409), finish.content)
        self.assertNotEqual(answers.status_code, 500)
        self.assertNotEqual(finish.status_code, 500)

    # --- auth / method edge cases ------------------------------------------------------------
    def test_revoked_or_deactivated_session_is_401(self):
        self.login(self.other)
        self.assertEqual(self.client.get("/api/me").status_code, 200)
        with connection.cursor() as cursor:
            cursor.execute("update public.profiles set active = false where id = %s", [self.other.pk])
        response = self.client.get(f"/api/profiles/{self.other.pk}")
        self.assertEqual(response.status_code, 401)

    def test_wrong_method_is_405_json(self):
        self.login(self.student)
        for method, url in (("post", "/api/me"), ("post", f"/api/groups/{self.group_id}"),
                            ("get", f"/api/sessions/{uuid4()}/answers"),
                            ("put", f"/api/profiles/{self.student.pk}")):
            with self.subTest(method=method, url=url):
                response = getattr(self.client, method)(url)
                self.assertEqual(response.status_code, 405)
                self.assertEqual(response.json(), {"error": "method_not_allowed"})

    def test_openapi_document_is_served_without_auth(self):
        self.client.logout()
        response = self.client.get("/api/v1/openapi.json")
        self.assertEqual(response.status_code, 200)
        self.assertIn("/api/telegram/webhook", response.json()["paths"])


def sample_payload(chat_id, text, chat_type="private"):
    return {"message": {"text": text, "chat": {"id": chat_id, "type": chat_type}}}


@override_settings(TELEGRAM_WEBHOOK_SECRET=WEBHOOK_SECRET)
class WebhookSkepticTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.student = make_account("student", "Алина Первая")
        cls.sibling = make_account("student", "Борис Первая")
        cls.manager = make_account("manager", "Марат Менеджер")
        cls.group_id = make_group("Группа А", manager=cls.manager, students=[cls.student, cls.sibling])
        with connection.cursor() as cursor:
            for student in (cls.student, cls.sibling):
                cursor.execute(
                    "insert into public.manager_students (manager_id, student_id) values (%s, %s)",
                    [cls.manager.pk, student.pk],
                )

    def post(self, payload=None, *, raw=None, secret=WEBHOOK_SECRET, extra=None):
        headers = dict(extra or {})
        if secret is not None:
            headers["HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN"] = secret
        body = raw if raw is not None else json.dumps(payload)
        return self.client.post(
            reverse("telegram_webhook"), data=body, content_type="application/json", **headers,
        )

    def make_code(self, student=None, name="Родитель"):
        """Creates a real link code through the manager SQL function (as the manager UI does)."""
        client = self.client_class()
        self.assertTrue(client.login(username=self.manager.username, password=PASSWORD))
        result = rpc_sync(
            self.manager.pk, client.session["auth_session_id"], "create_guardian_link_code",
            target_student=((student or self.student).pk, "uuid"), guardian_name=name,
        )
        return result["link_code"], result["guardian_id"]

    def link_state(self, code):
        return db_one(
            "select linked_at is not null from public.guardian_links where link_code = %s", [code],
        )

    # --- authentication ----------------------------------------------------------------------
    def test_secret_checked_before_body_and_method(self):
        self.assertEqual(self.post(raw="{", secret="x" * len(WEBHOOK_SECRET)).status_code, 401)
        self.assertEqual(self.post(raw="{", secret="").status_code, 401)
        self.assertEqual(self.client.get(reverse("telegram_webhook")).status_code, 405)

    def test_non_ascii_or_prefix_secret_is_401_not_500(self):
        for secret in ("секрет", WEBHOOK_SECRET[:-1], WEBHOOK_SECRET + "x", WEBHOOK_SECRET.upper()):
            with self.subTest(secret=secret):
                response = self.post(sample_payload(1, "/start"), secret=secret)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.json(), {"error": "unauthorized"})

    # --- body handling -----------------------------------------------------------------------
    def test_oversized_body_is_413(self):
        response = self.post(raw=json.dumps({"message": {"text": "a" * 70000}}))
        self.assertEqual(response.status_code, 413)
        self.assertEqual(response.json(), {"error": "payload_too_large"})

    def test_deeply_nested_json_is_400_not_500(self):
        response = self.post(raw="[" * 60000)
        self.assertEqual(response.status_code, 400, response.status_code)
        self.assertEqual(response.json(), {"error": "invalid_json"})

    def test_garbage_bodies_are_never_500(self):
        cases = {
            "empty": (b"", 400),
            "non_utf8": (b"\xff\xfe\x00", 400),
            "null": (b"null", 200),
            "array": (b"[]", 200),
            "string": (b'"x"', 200),
            "number": (b"42", 200),
            "message_string": (b'{"message":"x"}', 200),
            "chat_string": (b'{"message":{"text":"/start","chat":"x"}}', 200),
            "chat_null": (b'{"message":{"text":"/start","chat":null}}', 200),
            "text_number": (b'{"message":{"text":5,"chat":{"id":1,"type":"private"}}}', 200),
            "id_bool": (b'{"message":{"text":"/start","chat":{"id":true,"type":"private"}}}', 200),
            "id_huge": (b'{"message":{"text":"/start","chat":{"id":9007199254740993,"type":"private"}}}', 200),
            "id_float_huge": (b'{"message":{"text":"/start","chat":{"id":1e999,"type":"private"}}}', 200),
            "id_nan": (b'{"message":{"text":"/start","chat":{"id":NaN,"type":"private"}}}', None),
        }
        for name, (raw, status) in cases.items():
            with self.subTest(case=name):
                response = self.post(raw=raw)
                self.assertLess(response.status_code, 500, response.content[:120])
                if status is not None:
                    self.assertEqual(response.status_code, status)

    # --- chat type ---------------------------------------------------------------------------
    def test_group_chat_with_valid_code_does_not_burn_the_code(self):
        code, _ = self.make_code()
        for chat_id, chat_type in ((-100500, "supergroup"), (-5, "group"), (500, "group"),
                                   (500, "channel"), (-7, "private"), (0, "private")):
            with self.subTest(chat_id=chat_id, chat_type=chat_type):
                response = self.post(sample_payload(chat_id, f"/start {code}", chat_type))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), {"ok": True, "rejected": "group_chat_forbidden"})
        self.assertEqual(self.link_state(code), (False,))
        self.assertEqual(db_one("select count(*) from public.guardians where telegram_chat_id < 0")[0], 0)

    def test_missing_chat_type_is_rejected(self):
        code, _ = self.make_code()
        response = self.post({"message": {"text": f"/start {code}", "chat": {"id": 900}}})
        self.assertEqual(response.json(), {"ok": True, "rejected": "group_chat_forbidden"})
        self.assertEqual(self.link_state(code), (False,))

    # --- code parsing: parity with the JS regexes --------------------------------------------
    def test_lookalike_unicode_letters_are_not_a_valid_code(self):
        """JS /[A-Z0-9]/i does not match U+017F (long s) or U+212A (Kelvin sign)."""
        with connection.cursor() as cursor:
            guardian = uuid4()
            cursor.execute("insert into public.guardians (id, display_name) values (%s, 'P')", [guardian])
            cursor.execute(
                "insert into public.guardian_links (guardian_id, student_id, link_code, link_code_expires_at) "
                "values (%s, %s, 'ABCS12345', now() + interval '1 day')",
                [guardian, self.student.pk],
            )
        response = self.post(sample_payload(8800001, "/start ABCſ12345"))
        self.assertEqual(response.json()["text"], BAD_CODE_TEXT)
        response = self.post(sample_payload(8800001, "/start KKKKKKKK"))
        self.assertEqual(response.json()["text"], BAD_CODE_TEXT)
        self.assertEqual(
            db_one("select linked_at is null from public.guardian_links where link_code = 'ABCS12345'"),
            (True,),
        )

    def test_unicode_bot_suffix_is_not_matched_like_js_word_chars(self):
        """JS \\w is ASCII only, so none of route.ts's /start patterns match /start@Бот CODE and
        Next.js ignores the update ({ok: true, ignored: true}); the code must not be linked."""
        code, _ = self.make_code()
        response = self.post(sample_payload(8800002, f"/start@Бот {code}"))
        self.assertEqual(response.json(), {"ok": True, "ignored": True})
        self.assertEqual(self.link_state(code), (False,))

    def test_lowercase_suffix_and_bot_mention_codes_link(self):
        code, _ = self.make_code()
        response = self.post(sample_payload(8800003, f"  /START@Some_bot   {code.lower()}  \n"))
        self.assertEqual(response.json()["text"], LINKED_TEXT)

    def test_code_length_bounds(self):
        # create_guardian_link_code issues exactly 12 hex characters, nothing else is a code.
        for text in (
            "/start ABC12", "/start " + "A" * 33, "/start ABC 12345", "/start ABC12345 extra",
            "/start ABC123", "/start " + "A" * 32, "/start " + "A" * 11, "/start " + "A" * 13,
            "/start " + "G" * 12,
        ):
            with self.subTest(text=text):
                self.assertEqual(self.post(sample_payload(8800004, text)).json()["text"], BAD_CODE_TEXT)
        for text in ("/start " + "A" * 12, "/start 0123456789ab"):
            with self.subTest(text=text):
                self.assertEqual(self.post(sample_payload(8800004, text)).json()["text"], EXPIRED_CODE_TEXT)

    def test_non_start_text_is_ignored(self):
        for text in ("hello", "/stop", "/startx ABC12345", "start ABC12345", ""):
            with self.subTest(text=text):
                self.assertEqual(
                    self.post(sample_payload(8800005, text)).json(), {"ok": True, "ignored": True},
                )

    def test_help_and_reply_shapes_match_openapi(self):
        response = self.post(sample_payload(8800006, "/start"))
        self.assertEqual(
            response.json(),
            {"method": "sendMessage", "chat_id": 8800006, "text": HELP_TEXT},
        )
        response = self.post(sample_payload(8800006, "/start@MyBot"))
        self.assertEqual(response.json()["text"], HELP_TEXT)

    # --- code lifecycle ----------------------------------------------------------------------
    def test_code_cannot_be_used_twice_or_from_second_chat(self):
        code, guardian = self.make_code()
        self.assertEqual(self.post(sample_payload(8800010, f"/start {code}")).json()["text"], LINKED_TEXT)
        self.assertEqual(self.post(sample_payload(8800011, f"/start {code}")).json()["text"], EXPIRED_CODE_TEXT)
        self.assertEqual(self.post(sample_payload(8800010, f"/start {code}")).json()["text"], EXPIRED_CODE_TEXT)
        self.assertEqual(
            db_one("select telegram_chat_id from public.guardians where id = %s", [guardian]),
            (8800010,),
        )

    def test_expired_code_does_not_link(self):
        code, guardian = self.make_code()
        with connection.cursor() as cursor:
            cursor.execute(
                "update public.guardian_links set link_code_expires_at = now() - interval '1 second' "
                "where link_code = %s", [code],
            )
        self.assertEqual(self.post(sample_payload(8800012, f"/start {code}")).json()["text"], EXPIRED_CODE_TEXT)
        self.assertEqual(
            db_one("select telegram_chat_id from public.guardians where id = %s", [guardian]), (None,),
        )

    def test_code_for_deactivated_student_still_answers_without_500(self):
        code, _ = self.make_code()
        with connection.cursor() as cursor:
            cursor.execute("update public.profiles set active = false where id = %s", [self.student.pk])
        response = self.post(sample_payload(8800013, f"/start {code}"))
        self.assertLess(response.status_code, 500)

    def test_two_codes_from_one_parent_chat_merge_into_one_guardian(self):
        code1, g1 = self.make_code(self.student, "Мама")
        code2, g2 = self.make_code(self.sibling, "Мама")
        self.assertNotEqual(g1, g2)
        chat = 8800020
        self.assertEqual(self.post(sample_payload(chat, f"/start {code1}")).json()["text"], LINKED_TEXT)
        response = self.post(sample_payload(chat, f"/start {code2}"))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["text"], LINKED_TEXT)
        rows = db_all(
            "select count(distinct guardian_id), count(*) from public.guardian_links "
            "where linked_at is not null and student_id in (%s, %s)",
            [self.student.pk, self.sibling.pk],
        )
        self.assertEqual(rows, [(1, 2)])

    def test_database_failure_gives_503_and_not_500(self):
        from django.db import OperationalError

        code, _ = self.make_code()
        with patch("apps.notifications.telegram.service_rpc_sync", side_effect=OperationalError("down")):
            response = self.post(sample_payload(8800030, f"/start {code}"))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"error": "telegram_link_failed"})


# ---------------------------------------------------------------------------------------------
# Digest
# ---------------------------------------------------------------------------------------------
def ok_urlopen_response(status=200):
    response = MagicMock()
    response.__enter__.return_value.status = status
    return response


class DigestBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.manager = make_account("manager", "Менеджер Марат", phone="+998 90 111 22 33")
        cls.second_manager = make_account("manager", "Менеджер Вторая", phone="+998 91 444 55 66")
        cls.group_id = make_group("Digest группа", manager=cls.manager, days_ago=5)
        db_one("select 1")
        with connection.cursor() as cursor:
            cursor.execute(
                "update public.notification_settings set send_hour = 0, send_minute = 0 where singleton"
            )
        cls.counter = 0

    def student(self, name, *, manager=None, group_id=None):
        student = make_account("student", name)
        with connection.cursor() as cursor:
            cursor.execute(
                "insert into public.enrollments (group_id, student_id) values (%s, %s)",
                [group_id or self.group_id, student.pk],
            )
            if manager:
                cursor.execute(
                    "insert into public.manager_students (manager_id, student_id) values (%s, %s)",
                    [manager.pk, student.pk],
                )
        return student

    def overdue(self, student, *, days_ago=1, study_day=None, completed_offset=None, group_id=None):
        """An assignment whose deadline passed an hour ago (or completed late)."""
        with connection.cursor() as cursor:
            cursor.execute(
                "insert into public.assignments (student_id, group_id, assigned_on, study_day, deadline_at, "
                "completed_at) values (%s, %s, (now() at time zone 'Asia/Tashkent')::date - %s, %s, "
                "now() - interval '1 hour', %s) returning id",
                [student.pk, group_id or self.group_id, days_ago, study_day or days_ago,
                 None],
            )
            (assignment_id,) = cursor.fetchone()
        return assignment_id

    def guardian(self, students, chat_id, name="Родитель"):
        guardian_id = uuid4()
        with connection.cursor() as cursor:
            cursor.execute(
                "insert into public.guardians (id, display_name, telegram_chat_id) values (%s, %s, %s)",
                [guardian_id, name, chat_id],
            )
            for student in students:
                cursor.execute(
                    "insert into public.guardian_links (guardian_id, student_id, linked_at) "
                    "values (%s, %s, now())",
                    [guardian_id, student.pk],
                )
        return guardian_id

    def today(self):
        return db_one("select to_char((now() at time zone 'Asia/Tashkent')::date, 'DD.MM.YYYY')")[0]

    def notifications_for(self, guardian_id):
        return db_all(
            "select status, message_text, attempt_count, next_attempt_at, last_error, report_date, dedup_key "
            "from public.notifications where guardian_id = %s order by created_at, id",
            [guardian_id],
        )

    @contextmanager
    def telegram(self, handler=None):
        """Patches only the network call. handler(chat_id, text) -> status code or raises."""
        sent = []

        def fake_urlopen(request, timeout=None):
            payload = json.loads(request.data.decode("utf-8"))
            sent.append(payload)
            outcome = handler(payload["chat_id"], payload["text"]) if handler else 200
            if isinstance(outcome, BaseException):
                raise outcome
            return ok_urlopen_response(outcome)

        with override_settings(TELEGRAM_NOTIFICATIONS_ENABLED="true", TELEGRAM_BOT_TOKEN="bot-token"), patch(
            "apps.notifications.digest.urllib.request.urlopen", side_effect=fake_urlopen,
        ):
            yield sent


class DigestSkepticTests(DigestBase):
    def test_parent_with_two_children_gets_one_message_with_separate_lines(self):
        a = self.student("Алиса Котова", manager=self.manager)
        b = self.student("Борис Котов", manager=self.manager)
        self.overdue(a)
        self.overdue(b)
        guardian = self.guardian([a, b], 7700001)
        with self.telegram() as sent:
            self.assertEqual(notifications.run_telegram_digest(), (1, 0, 0))
        self.assertEqual(len(sent), 1)
        text = sent[0]["text"]
        self.assertEqual(sent[0]["chat_id"], 7700001)
        self.assertEqual(text.count("👤 Алиса Котова"), 1)
        self.assertEqual(text.count("👤 Борис Котов"), 1)
        self.assertEqual(text.count("⛔ Задание за"), 2)
        self.assertEqual(text.count("📞 Вопросы"), 1)
        self.assertIn("+998 90 111 22 33", text)
        self.assertEqual(len(self.notifications_for(guardian)), 1)

    def test_message_text_matches_spec_template_exactly(self):
        a = self.student("Алиса Котова", manager=self.manager)
        assignment_id = self.overdue(a, days_ago=2)
        guardian = self.guardian([a], 7700002)
        with self.telegram() as sent:
            notifications.run_telegram_digest()
        day = db_one(
            "select to_char(assigned_on, 'DD.MM.YYYY') from public.assignments where id = %s",
            [assignment_id],
        )[0]
        self.assertEqual(
            sent[0]["text"],
            f"📚 Stanford Vocabulary · {self.today()}\n\n"
            "👤 Алиса Котова\n"
            f"⛔ Задание за {day} не выполнено: 0 из 0 слов\n\n"
            "📞 Вопросы: +998 90 111 22 33",
        )
        self.assertIs(sent[0]["disable_web_page_preview"], True)
        self.assertEqual(set(sent[0]), {"chat_id", "text", "disable_web_page_preview"})
        self.assertTrue(self.notifications_for(guardian))

    def digest_text(self, guardian):
        (row,) = self.notifications_for(guardian)
        return row[1]

    def test_two_children_with_the_same_phone_share_one_footer_line(self):
        a = self.student("Алиса Котова", manager=self.manager)
        b = self.student("Борис Котов", manager=self.manager)
        a_assignment = self.overdue(a, days_ago=2)
        b_assignment = self.overdue(b, days_ago=1)
        guardian = self.guardian([a, b], 7700021)
        with self.telegram():
            notifications.run_telegram_digest()
        day_a = db_one("select to_char(assigned_on, 'DD.MM.YYYY') from public.assignments where id = %s", [a_assignment])[0]
        day_b = db_one("select to_char(assigned_on, 'DD.MM.YYYY') from public.assignments where id = %s", [b_assignment])[0]
        self.assertEqual(
            self.digest_text(guardian),
            f"📚 Stanford Vocabulary · {self.today()}\n\n"
            "👤 Алиса Котова\n"
            f"⛔ Задание за {day_a} не выполнено: 0 из 0 слов\n\n"
            "👤 Борис Котов\n"
            f"⛔ Задание за {day_b} не выполнено: 0 из 0 слов\n\n"
            "📞 Вопросы: +998 90 111 22 33",
        )

    def test_two_children_with_different_phones_get_a_footer_line_each(self):
        a = self.student("Алиса Котова", manager=self.manager)
        b = self.student("Борис Котов", manager=self.second_manager)
        self.overdue(a)
        self.overdue(b)
        guardian = self.guardian([a, b], 7700022)
        with self.telegram():
            notifications.run_telegram_digest()
        text = self.digest_text(guardian)
        self.assertTrue(text.endswith(
            "\n\n📞 Вопросы:\n"
            "Алиса Котова — +998 90 111 22 33\n"
            "Борис Котов — +998 91 444 55 66"
        ))
        self.assertNotIn("Вопросы: +998", text)
        self.assertEqual(text.count("📞"), 1)

    def test_review_debt_line_and_plurals(self):
        a = self.student("Алиса Котова", manager=self.manager)
        self.overdue(a)
        guardian = self.guardian([a], 7700023)
        with connection.cursor() as cursor:
            cursor.execute(
                "insert into public.vocabulary_imports (owner_id, file_hash, rows, committed_at) "
                "values (%s, md5(random()::text) || md5(random()::text), '[]', now()) returning id",
                [self.manager.pk],
            )
            (import_id,) = cursor.fetchone()
            senses = []
            versions = []
            for number in range(2):
                cursor.execute(
                    "insert into public.word_senses (word_key, sense_key) values (%s, 'fixture') returning id",
                    [f"digest-{uuid4()}"],
                )
                senses.append(cursor.fetchone()[0])
                cursor.execute(
                    "insert into public.word_versions (sense_id, version, import_id, content) "
                    "values (%s, 1, %s, '{\"word\": \"w\", \"translation\": \"слово\"}'::jsonb) returning id",
                    [senses[-1], import_id],
                )
                versions.append(cursor.fetchone()[0])
            cursor.execute(
                "select id from public.assignments where student_id = %s", [a.pk],
            )
            (assignment_id,) = cursor.fetchone()
            for position, (sense, version) in enumerate(zip(senses, versions), 1):
                cursor.execute(
                    "insert into public.assignment_items (assignment_id, position, word_version_id) "
                    "values (%s, %s, %s)",
                    [assignment_id, position, version],
                )
                cursor.execute(
                    "insert into public.learner_word_state "
                    "(student_id, sense_id, word_version_id, next_due_at, next_interval) "
                    "values (%s, %s, %s, now() - interval '3 days', '2d')",
                    [a.pk, sense, version],
                )
        with self.telegram():
            notifications.run_telegram_digest()
        text = self.digest_text(guardian)
        self.assertIn("не выполнено: 0 из 2 слов\n🔁 Повторение: 2 слова ждут повторения", text)

    def test_long_digest_is_cut_by_whole_lines_with_plural_and_stays_within_telegram_limit(self):
        a = self.student("Алиса Котова", manager=self.manager)
        for days_ago in range(1, 141):
            self.overdue(a, days_ago=days_ago)
        guardian = self.guardian([a], 7700024)
        with self.telegram() as sent:
            notifications.run_telegram_digest()
        text = self.digest_text(guardian)
        self.assertEqual(sent[0]["text"], text)
        self.assertLessEqual(len(text), 4096)
        lines = text.split("\n")
        self.assertTrue(lines[0].startswith("📚 Stanford Vocabulary · "))
        self.assertEqual(lines[2], "👤 Алиса Котова")
        task_lines = [line for line in lines if line.startswith("⛔ Задание за ")]
        for line in task_lines:
            self.assertRegex(line, r"^⛔ Задание за \d\d\.\d\d\.\d{4} не выполнено: 0 из 0 слов$")
        dropped = 140 - len(task_lines)
        self.assertGreater(dropped, 0)
        more = [line for line in lines if line.startswith("И ещё ")]
        self.assertEqual(len(more), 1)
        match = re.fullmatch(r"И ещё (\d+) (уведомление|уведомления|уведомлений) — подробности у менеджера", more[0])
        self.assertIsNotNone(match, more[0])
        self.assertEqual(int(match.group(1)), dropped)
        number = dropped
        if number % 10 == 1 and number % 100 != 11:
            word = "уведомление"
        elif 2 <= number % 10 <= 4 and not 12 <= number % 100 <= 14:
            word = "уведомления"
        else:
            word = "уведомлений"
        self.assertEqual(match.group(2), word)
        self.assertTrue(text.endswith("\n\nИ ещё " + f"{dropped} {word} — подробности у менеджера\n\n📞 Вопросы: +998 90 111 22 33"))

    def test_many_children_with_distinct_long_phones_stay_within_limit_and_footer_matches_body(self):
        children = []
        for number in range(40):
            manager = make_account("manager", f"Менеджер {number}", phone=f"+998 90 {number:03d} " + "7" * 80)
            child = self.student(f"Ученик Очень-Длинное-Имя-{number:02d}", manager=manager)
            self.overdue(child)
            children.append(child)
        guardian = self.guardian(children, 7700090)
        with self.telegram():
            notifications.run_telegram_digest()
        text = self.digest_text(guardian)
        self.assertLessEqual(len(text), 4096)
        body, _, footer = text.partition("\n\n📞 Вопросы:")
        kept = [line[2:] for line in body.split("\n") if line.startswith("👤 ")]
        self.assertTrue(kept)
        footer_names = [line.split(" — ")[0] for line in footer.split("\n") if " — " in line]
        # Only children whose block is in the body are listed in the footer.
        self.assertTrue(set(footer_names) <= set(kept))
        self.assertTrue(footer_names)
        for line in footer.split("\n")[1:]:
            self.assertRegex(line, r"^Ученик Очень-Длинное-Имя-\d\d — \+998 90 \d{3} 7{80}$")

    def test_children_with_different_managers_get_a_contact_each(self):
        a = self.student("Алиса Котова", manager=self.manager)
        b = self.student("Борис Котов", manager=self.second_manager)
        self.overdue(a)
        self.overdue(b)
        self.guardian([a, b], 7700003)
        with self.telegram() as sent:
            notifications.run_telegram_digest()
        text = sent[0]["text"]
        self.assertIn("+998 90 111 22 33", text)
        self.assertIn("+998 91 444 55 66", text)

    def test_unknown_manager_falls_back_to_default_phone(self):
        a = self.student("Алиса Котова")
        with connection.cursor() as cursor:
            cursor.execute("update public.groups set manager_id = null where id = %s", [self.group_id])
        self.overdue(a)
        self.guardian([a], 7700004)
        default = db_one("select default_manager_phone from public.notification_settings")[0]
        with self.telegram() as sent:
            notifications.run_telegram_digest()
        self.assertTrue(sent[0]["text"].endswith(f"\n\n📞 Вопросы: {default}"))

    def test_rerun_command_and_endpoint_do_not_duplicate(self):
        a = self.student("Алиса Котова", manager=self.manager)
        self.overdue(a)
        guardian = self.guardian([a], 7700005)
        with self.telegram() as sent:
            call_command("send_telegram_digest")
            call_command("send_telegram_digest")
            with override_settings(CRON_SECRET=CRON_SECRET):
                for _ in range(2):
                    response = self.client.get(
                        reverse("telegram_digest"), HTTP_AUTHORIZATION=f"Bearer {CRON_SECRET}",
                    )
                    self.assertEqual(response.json(), {"processed": 0, "stale": 0})
        self.assertEqual(len(sent), 1)
        self.assertEqual(len(self.notifications_for(guardian)), 1)

    def test_new_debt_after_first_run_same_day_is_not_resent_as_duplicate(self):
        a = self.student("Алиса Котова", manager=self.manager)
        self.overdue(a, days_ago=1)
        guardian = self.guardian([a], 7700006)
        with self.telegram() as sent:
            notifications.run_telegram_digest()
            self.overdue(a, days_ago=2, study_day=2)
            notifications.run_telegram_digest()
        self.assertEqual(len(sent), 1)
        self.assertEqual(len(self.notifications_for(guardian)), 1)

    def test_report_date_is_tashkent_day(self):
        a = self.student("Алиса Котова", manager=self.manager)
        self.overdue(a)
        guardian = self.guardian([a], 7700007)
        with self.telegram():
            notifications.run_telegram_digest()
        tashkent_day = db_one("select (now() at time zone 'Asia/Tashkent')::date")[0]
        (row,) = self.notifications_for(guardian)
        self.assertEqual(row[5], tashkent_day)
        self.assertEqual(row[6], f"daily_digest:{guardian}:{tashkent_day.isoformat()}")

    def test_digest_waits_for_send_time_in_tashkent(self):
        hour, minute, wraps = db_one(
            "select extract(hour from now() at time zone 'Asia/Tashkent')::int, "
            "extract(minute from now() at time zone 'Asia/Tashkent')::int, "
            "extract(hour from now() at time zone 'Asia/Tashkent') >= 22"
        )
        if wraps:
            self.skipTest("too close to local midnight to set a later send time")
        with connection.cursor() as cursor:
            cursor.execute(
                "update public.notification_settings set send_hour = %s, send_minute = 0", [hour + 1],
            )
        a = self.student("Алиса Котова", manager=self.manager)
        self.overdue(a)
        guardian = self.guardian([a], 7700008)
        with self.telegram() as sent:
            self.assertEqual(notifications.run_telegram_digest(), (0, 0, 0))
        self.assertEqual(sent, [])
        self.assertEqual(self.notifications_for(guardian), [])
        self.assertEqual(db_one("select last_built_on from public.notification_settings")[0], None)

    def test_unlinked_inactive_or_chatless_guardians_get_nothing(self):
        a = self.student("Алиса Котова", manager=self.manager)
        inactive = self.student("Неактивный Ученик", manager=self.manager)
        self.overdue(a)
        self.overdue(inactive)
        with connection.cursor() as cursor:
            cursor.execute("update public.profiles set active = false where id = %s", [inactive.pk])
        unlinked = uuid4()
        with connection.cursor() as cursor:
            cursor.execute(
                "insert into public.guardians (id, display_name, telegram_chat_id) values (%s, 'П', 7700009)",
                [unlinked],
            )
            cursor.execute(
                "insert into public.guardian_links (guardian_id, student_id, link_code, link_code_expires_at) "
                "values (%s, %s, 'WAITING1234', now() + interval '1 day')",
                [unlinked, a.pk],
            )
        chatless = self.guardian([a], None)
        for_inactive = self.guardian([inactive], 7700010)
        with self.telegram() as sent:
            self.assertEqual(notifications.run_telegram_digest(), (0, 0, 0))
        self.assertEqual(sent, [])
        for guardian in (unlinked, chatless, for_inactive):
            self.assertEqual(self.notifications_for(guardian), [])

    def test_late_closure_is_reported_as_closed_not_as_open_debt(self):
        a = self.student("Алиса Котова", manager=self.manager)
        assignment_id = self.overdue(a)
        # Send time 00:00 Tashkent: window = previous local day. Closed 23:00 yesterday, deadline 21:00.
        with connection.cursor() as cursor:
            cursor.execute(
                "update public.assignments set deadline_at = "
                "(now() at time zone 'Asia/Tashkent')::date::timestamp at time zone 'Asia/Tashkent' "
                "- interval '3 hours', completed_at = "
                "(now() at time zone 'Asia/Tashkent')::date::timestamp at time zone 'Asia/Tashkent' "
                "- interval '1 hour' where id = %s", [assignment_id],
            )
        guardian = self.guardian([a], 7700011)
        with self.telegram() as sent:
            notifications.run_telegram_digest()
        self.assertEqual(len(sent), 1)
        self.assertIn("⏰ Задание за", sent[0]["text"])
        self.assertIn("сдано с опозданием", sent[0]["text"])
        self.assertNotIn("не выполнено", sent[0]["text"])
        self.assertTrue(self.notifications_for(guardian))

    def test_more_than_twenty_parents_are_all_served_by_one_scheduled_run(self):
        """SPEC: one report per parent at 10:00. One cron/command run must not leave parents unsent."""
        guardians = []
        for index in range(23):
            student = self.student(f"Ученик {index:02d}", manager=self.manager)
            self.overdue(student)
            guardians.append(self.guardian([student], 7710000 + index))
        with self.telegram() as sent:
            call_command("send_telegram_digest")
        self.assertEqual(len(sent), 23, f"only {len(sent)} of 23 parents got the daily report")


class DigestFailureTests(DigestBase):
    def two_parents(self):
        a = self.student("Алиса Котова", manager=self.manager)
        b = self.student("Борис Орлов", manager=self.manager)
        self.overdue(a)
        self.overdue(b)
        return self.guardian([a], 7720001), self.guardian([b], 7720002)

    def test_retryable_failure_is_kept_not_resent_immediately_then_succeeds(self):
        g1, _ = self.two_parents()
        with self.telegram(lambda chat, text: 429 if chat == 7720001 else 200) as sent:
            self.assertEqual(notifications.run_telegram_digest(), (2, 0, 0))
            self.assertEqual(len([s for s in sent if s["chat_id"] == 7720001]), 1)
            self.assertEqual(notifications.run_telegram_digest(), (0, 0, 0))
        (row,) = self.notifications_for(g1)
        self.assertEqual(row[0], "failed_retryable")
        self.assertIsNotNone(row[3])
        with connection.cursor() as cursor:
            cursor.execute("update public.notifications set next_attempt_at = now() - interval '1 minute'")
        with self.telegram() as sent:
            self.assertEqual(notifications.run_telegram_digest(), (1, 0, 0))
            self.assertEqual(notifications.run_telegram_digest(), (0, 0, 0))
        self.assertEqual([s["chat_id"] for s in sent], [7720001])
        self.assertEqual(self.notifications_for(g1)[0][0], "sent")

    def test_retries_are_bounded(self):
        g1, _ = self.two_parents()
        total = 0
        with self.telegram(lambda chat, text: 429) as sent:
            for _ in range(10):
                with connection.cursor() as cursor:
                    cursor.execute(
                        "update public.notifications set next_attempt_at = now() - interval '1 minute' "
                        "where status = 'failed_retryable'"
                    )
                notifications.run_telegram_digest()
            total = len(sent)
        self.assertLessEqual(total, 2 * 5)
        for row in self.notifications_for(g1):
            self.assertEqual(row[0], "failed_permanent")
            self.assertIn("retry_limit_reached", row[4])

    def test_permanent_error_is_not_retried(self):
        g1, _ = self.two_parents()
        with self.telegram(lambda chat, text: 403) as sent:
            notifications.run_telegram_digest()
            notifications.run_telegram_digest()
        self.assertEqual(len(sent), 2)
        (row,) = self.notifications_for(g1)
        self.assertEqual((row[0], row[4]), ("failed_permanent", "http_403"))

    def test_http_exception_from_one_send_does_not_lose_other_parents(self):
        """BadStatusLine/IncompleteRead are not OSError: one broken connection must not abort the run."""
        g1, g2 = self.two_parents()

        def handler(chat, text):
            return http.client.BadStatusLine("garbage") if chat == 7720001 else 200

        with self.telegram(handler) as sent:
            try:
                result = notifications.run_telegram_digest()
            except Exception as exc:  # noqa: BLE001 - the point is to see what escapes
                self.fail(f"digest run aborted with {type(exc).__name__}: {exc}")
        self.assertEqual(result, (2, 0, 0))
        self.assertEqual(self.notifications_for(g2)[0][0], "sent")
        self.assertEqual(self.notifications_for(g1)[0][0], "failed_permanent")
        self.assertEqual(self.notifications_for(g1)[0][4], "delivery_outcome_unknown")
        self.assertEqual(len(sent), 2)

    def test_crash_mid_run_does_not_silently_drop_unsent_parents(self):
        """An escaping exception must not leave other claimed rows to expire as 'outcome unknown'
        although nothing was ever sent to them."""
        g1, g2 = self.two_parents()
        calls = []

        def handler(chat, text):
            calls.append(chat)
            return MemoryError("boom") if len(calls) == 1 else 200

        with self.telegram(handler):
            try:
                notifications.run_telegram_digest()
            except MemoryError:
                pass
        with connection.cursor() as cursor:
            cursor.execute(
                "update public.notifications set delivery_claimed_at = now() - interval '6 minutes' "
                "where delivery_claimed_at is not null"
            )
        with self.telegram(handler):
            notifications.run_telegram_digest()
        never_sent = [
            chat for chat, guardian in ((7720001, g1), (7720002, g2))
            if chat not in calls and self.notifications_for(guardian)[0][0] != "sent"
        ]
        self.assertEqual(never_sent, [], "parent never got a message and the notification is dead")

    def test_stale_claim_is_counted_and_failed_record_makes_503(self):
        from apps.core.db import StateConflict

        self.two_parents()
        with self.telegram(), patch(
            "apps.notifications.digest.service_rpc_sync", side_effect=StateConflict("notification_not_claimed"),
        ):
            self.assertEqual(notifications.run_telegram_digest(), (0, 2, 0))

    def test_record_failure_returns_openapi_error_and_command_fails(self):
        from django.core.management.base import CommandError

        self.two_parents()
        with override_settings(CRON_SECRET=CRON_SECRET), self.telegram(), patch(
            "apps.notifications.digest.service_rpc_sync", side_effect=RuntimeError("db down"),
        ):
            response = self.client.get(
                reverse("telegram_digest"), HTTP_AUTHORIZATION=f"Bearer {CRON_SECRET}",
            )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"error": "digest_record_failed", "processed": 0, "stale": 0})

    def test_claim_failure_and_missing_token(self):
        with override_settings(
            CRON_SECRET=CRON_SECRET, TELEGRAM_NOTIFICATIONS_ENABLED="true", TELEGRAM_BOT_TOKEN="",
        ):
            response = self.client.get(
                reverse("telegram_digest"), HTTP_AUTHORIZATION=f"Bearer {CRON_SECRET}",
            )
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json(), {"error": "digest_delivery_not_configured"})
        with override_settings(
            CRON_SECRET=CRON_SECRET, TELEGRAM_NOTIFICATIONS_ENABLED="true", TELEGRAM_BOT_TOKEN="t",
        ), patch("apps.notifications.digest.service_query_sync", side_effect=RuntimeError("down")):
            response = self.client.get(
                reverse("telegram_digest"), HTTP_AUTHORIZATION=f"Bearer {CRON_SECRET}",
            )
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json(), {"error": "digest_claim_failed"})

    def test_endpoint_auth_edge_cases(self):
        url = reverse("telegram_digest")
        with override_settings(CRON_SECRET=CRON_SECRET, TELEGRAM_NOTIFICATIONS_ENABLED=""):
            for header in ("", CRON_SECRET, "bearer " + CRON_SECRET, f"Bearer {CRON_SECRET} ",
                           "Bearer секрет", f"Basic {CRON_SECRET}"):
                with self.subTest(header=header):
                    response = self.client.get(url, HTTP_AUTHORIZATION=header)
                    self.assertEqual(response.status_code, 401)
                    self.assertEqual(response.json(), {"error": "unauthorized"})
            self.assertEqual(self.client.post(url).status_code, 405)

    def test_telegram_error_text_never_contains_bot_token(self):
        g1, _ = self.two_parents()
        with self.telegram(lambda chat, text: 400):
            notifications.run_telegram_digest()
        dump = json.dumps(db_all("select last_error, message_text from public.notifications"))
        dump += json.dumps(db_all("select provider_response, error_message from public.delivery_attempts"))
        self.assertNotIn("bot-token", dump)

    def test_stale_retryable_older_than_24h_is_never_sent(self):
        g1, _ = self.two_parents()
        with self.telegram(lambda chat, text: 429):
            notifications.run_telegram_digest()
        with connection.cursor() as cursor:
            cursor.execute(
                "update public.notifications set created_at = now() - interval '25 hours', "
                "next_attempt_at = now() - interval '1 minute'"
            )
        with self.telegram() as sent:
            notifications.run_telegram_digest()
        self.assertEqual(sent, [])
        self.assertEqual({row[0] for g in (g1,) for row in self.notifications_for(g)}, {"failed_permanent"})
