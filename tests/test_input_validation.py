"""Server-side input validation: no 500 for bad input, and the documented limits.

Every case of the 2026-12-11 inputs audit (section 4, "real 500s") has a test here, plus a
rejection and a valid boundary value for each new limit (apps/core/validation.py).
"""
import json
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from django.core.management import call_command
from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.core.management.base import CommandError

from apps.core import validation as v
from apps.core.db import InvalidInput, rpc_sync
from apps.accounts.models import Account
from apps.notifications.telegram import BAD_CODE_TEXT, EXPIRED_CODE_TEXT

from . import test_account, test_admin, test_pages, test_staff

NUL = "\x00"
BIDI = "\u202e"  # RIGHT-TO-LEFT OVERRIDE
LINE_SEP = "\u2028"
ARABIC_THREE = "\u0663"


# --------------------------------------------------------------------------- helpers


class ValidationHelperTests(SimpleTestCase):
    def test_clean_text_strips_and_checks_length_bounds(self):
        self.assertEqual(v.clean_text("  привет  ", max_len=10), "привет")
        self.assertEqual(v.clean_text("a" * 250, max_len=250), "a" * 250)
        with self.assertRaises(v.InputError):
            v.clean_text("a" * 251, max_len=250)
        with self.assertRaises(v.InputError):
            v.clean_text("ab", max_len=10, min_len=3)
        self.assertEqual(v.clean_text("abc", max_len=10, min_len=3), "abc")

    def test_clean_text_rejects_empty_and_whitespace_only(self):
        for value in ("", "   ", "\t \n", " ", None):
            with self.subTest(value=value), self.assertRaises(v.InputError):
                v.clean_text(value, max_len=10)
        self.assertEqual(v.clean_text("  ", max_len=10, min_len=0), "")

    def test_clean_text_rejects_nul_control_and_bidi(self):
        for bad in (f"a{NUL}b", "a\x07b", "a\x1bb", "a\x85b", f"a{BIDI}b", "a\u2066b", "a\u2069b", f"a{LINE_SEP}b"):
            with self.subTest(bad=bad), self.assertRaises(v.InputError):
                v.clean_text(bad, max_len=20)

    def test_clean_text_newlines_only_when_allowed(self):
        with self.assertRaises(v.InputError):
            v.clean_text("a\nb", max_len=10)
        with self.assertRaises(v.InputError):
            v.clean_text("a\tb", max_len=10)
        self.assertEqual(v.clean_text("a\r\nb", max_len=10, allow_newlines=True), "a\nb")
        self.assertEqual(v.clean_text("a\tb", max_len=10, allow_newlines=True), "a\tb")
        with self.assertRaises(v.InputError):
            v.clean_text(f"a\n{NUL}", max_len=10, allow_newlines=True)

    def test_clean_text_rejects_non_strings(self):
        with self.assertRaises(v.InputError):
            v.clean_text(5, max_len=10)

    def test_clean_int_accepts_ascii_digits_only(self):
        self.assertEqual(v.clean_int("1", min=1, max=100), 1)
        self.assertEqual(v.clean_int("100", min=1, max=100), 100)
        for bad in ("0", "101", "", " 1", "1 ", "+1", "1_0", ARABIC_THREE, "٢٥", "１", "1.5", "1e2", "-1", "x", "9" * 5000, None, True):
            with self.subTest(bad=bad), self.assertRaises(v.InputError):
                v.clean_int(bad, min=1, max=100)
        self.assertEqual(v.clean_int("-5", min=-10, max=10), -5)

    def test_clean_date_window_and_format(self):
        self.assertEqual(v.clean_date("2020-01-01"), date(2020, 1, 1))
        self.assertEqual(v.clean_date("2100-12-31"), date(2100, 12, 31))
        for bad in ("2019-12-31", "2101-01-01", "0001-01-01", "9999-12-31", "2026-02-30", "2026-2-3",
                    "０２６-01-01", "２０２６-０１-０１", "2026-01-01 ", "", None, "2026-01-01\x00"):
            with self.subTest(bad=bad), self.assertRaises(v.InputError):
                v.clean_date(bad)
        self.assertEqual(
            v.clean_date("2021-06-01", min=date(2021, 6, 1), max=date(2021, 6, 1)), date(2021, 6, 1),
        )

    def test_clean_phone(self):
        for good in ("1234567", "+998 90 123-45-67", "+" + "9" * 19, "8-800-555-35-35"):
            with self.subTest(good=good):
                self.assertEqual(v.clean_phone(good), good)
        for bad in ("123456", "9" * 21, "abc", "12345 67a", f"1234567{NUL}", "+", "12-+-3456789", "(999) 123-45-67"):
            with self.subTest(bad=bad), self.assertRaises(v.InputError):
                v.clean_phone(bad)

    def test_clean_person_name(self):
        for good in ("Алина", "Anne-Marie O'Neil", "Мария Ивановна", "J. R. R. Tolkien", "А" * 80):
            with self.subTest(good=good):
                self.assertTrue(v.clean_person_name(good))
        for bad in ("А" * 81, "Ali2", "😀", "", " ", "---", f"A{BIDI}B", f"A{NUL}", "A\nB"):
            with self.subTest(bad=bad), self.assertRaises(v.InputError):
                v.clean_person_name(bad)

    def test_load_json_caps(self):
        self.assertEqual(v.load_json(b'{"a": [1, 2]}'), {"a": [1, 2]})
        self.assertEqual(v.load_json(b"", allow_empty=True), {})
        bad_bodies = {
            "empty": b"",
            "not json": b"{",
            "non utf8": b"\xff\xfe\x00",
            "nan": b'{"a": NaN}',
            "deep": b"[" * 100000,
            "depth_9": b"[" * 9 + b"]" * 9,
            "huge int": b'{"a": ' + b"9" * 5000 + b"}",
            "too big": b'{"a": "' + b"x" * (v.JSON_MAX_BYTES + 1) + b'"}',
        }
        for name, body in bad_bodies.items():
            with self.subTest(case=name), self.assertRaises(v.InputError):
                v.load_json(body)
        self.assertEqual(v.load_json(b"[" * 8 + b"]" * 8), [[[[[[[[]]]]]]]])
        # Brackets inside strings do not count towards the depth.
        self.assertEqual(v.load_json(b'{"a": "[[[[[[[[[[[[["}'), {"a": "[[[[[[[[[[[[["})

    def test_int_in_range(self):
        for good in (0, 5, 100000, 2.0):
            self.assertTrue(v.int_in_range(good, 0, 100000))
        for bad in (-1, 100001, 2**31, 1e40, float("inf"), 1.5, True, "1", None):
            with self.subTest(bad=bad):
                self.assertFalse(v.int_in_range(bad, 0, 100000))


class LegacyErrorMappingTests(TestCase):
    """rpc_sync maps SQLSTATE class 22 (and psycopg's NUL DataError) to InvalidInput."""

    @classmethod
    def setUpTestData(cls):
        test_pages.StudentPagesTests.setUpTestData.__func__(cls)

    create_account = classmethod(test_pages.StudentPagesTests.create_account.__func__)
    login = test_pages.StudentPagesTests.login

    def test_bad_uuid_syntax_is_invalid_input(self):
        session = self.login()
        with self.assertRaises(InvalidInput) as caught:
            rpc_sync(self.student.pk, session, "read_assignment_check", target=("not-a-uuid", "uuid"))
        self.assertEqual(caught.exception.__cause__.diag.sqlstate, "22P02")

    def test_nul_byte_is_invalid_input(self):
        session = self.login()
        with self.assertRaises(InvalidInput):
            rpc_sync(self.student.pk, session, "read_assignment_check", target=(f"{uuid4()}{NUL}", "uuid"))

    def test_invalid_input_is_a_database_error_so_existing_handlers_still_catch_it(self):
        from django.db import DatabaseError

        self.assertTrue(issubclass(InvalidInput, DatabaseError))

    def test_unhandled_invalid_input_becomes_400_not_500(self):
        self.login()
        with patch("apps.learning.views.rpc", side_effect=InvalidInput("boom")):
            response = self.client.get(self.check_url)
        self.assertEqual(response.status_code, 400)
        with patch("apps.api.views.rpc", side_effect=InvalidInput("boom")):
            response = self.client.post(
                "/api/sessions/events", data=json.dumps(FocusApiTests.payload()),
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "invalid_payload")


# --------------------------------------------------------------------------- student answers


class StudentAnswerInputTests(TestCase):
    create_account = classmethod(test_pages.StudentPagesTests.create_account.__func__)
    login = test_pages.StudentPagesTests.login
    start_check = test_pages.StudentPagesTests.start_check
    read_check = test_pages.StudentPagesTests.read_check

    @classmethod
    def setUpTestData(cls):
        test_pages.StudentPagesTests.setUpTestData.__func__(cls)

    def post_answer(self, answer, question, step="write"):
        return self.client.post(self.check_url, {"step": step, "question": question, "answer": answer})

    def assert_rejected_and_attempt_not_spent(self, answer):
        session = self.login()
        question = self.start_check().context["state"]["question"]
        response = self.post_answer(answer, question)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(urlsplit(response["Location"]).query, "notice=invalid_answer")
        page = self.client.get(response["Location"])
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Введите ответ")
        saved = self.read_check(self.student, session, self.assignment_id)
        self.assertEqual((saved["phase"], saved["question"]), ("question", question))

    def test_whitespace_only_answer_is_a_form_error_not_a_wrong_attempt(self):
        for answer in ("   ", "\t", "   "):
            with self.subTest(answer=answer):
                self.assert_rejected_and_attempt_not_spent(answer)

    def test_empty_answer_is_a_form_error(self):
        self.assert_rejected_and_attempt_not_spent("")

    def test_answer_over_250_characters_is_a_form_error_not_500(self):
        self.assert_rejected_and_attempt_not_spent("a" * 251)
        self.assert_rejected_and_attempt_not_spent("a" * 1_000_000)

    def test_nul_control_and_bidi_answers_are_form_errors_not_500(self):
        for answer in (f"a{NUL}b", "a\x07", f"a{BIDI}b", "a\nb"):
            with self.subTest(answer=answer):
                self.assert_rejected_and_attempt_not_spent(answer)

    def assert_accepted(self, answer):
        session = self.login()
        question = self.start_check().context["state"]["question"]
        response = self.post_answer(answer, question)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(urlsplit(response["Location"]).query, "")
        saved = self.read_check(self.student, session, self.assignment_id)
        # A wrong word is accepted as a try and the question stays open.
        self.assertEqual((saved["question"], saved["attempts"], saved["last_answer"]), (question, 1, answer))

    def test_answer_of_exactly_250_characters_is_accepted(self):
        self.assert_accepted("a" * 250)

    def test_answer_of_1_character_is_accepted(self):
        self.assert_accepted("x")

    def test_skip_does_not_require_an_answer(self):
        session = self.login()
        question = self.start_check().context["state"]["question"]
        response = self.client.post(self.check_url, {"step": "skip", "question": question, "answer": ""})
        self.assertEqual(urlsplit(response["Location"]).query, "")
        saved = self.read_check(self.student, session, self.assignment_id)
        self.assertNotEqual((saved["phase"], saved["question"]), ("question", question))

    def test_question_number_must_be_ascii_digits(self):
        self.login()
        question = self.start_check().context["state"]["question"]
        for bad in (ARABIC_THREE, "1_0", " 1", "+1", "10001", "-1", "9" * 5000):
            with self.subTest(question=bad):
                response = self.post_answer("x", bad)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(urlsplit(response["Location"]).query, "")
        self.assertEqual(self.client.get(self.check_url).context["state"]["question"], question)

    def test_followup_and_review_reject_bad_answers_before_the_database(self):
        self.login()
        followup = reverse("followup", args=[self.assignment_id])
        review = reverse("review_session", args=[uuid4()])
        for answer in (f"a{NUL}", "a" * 251, "   "):
            with self.subTest(answer=answer):
                response = self.client.post(followup, {
                    "step": "write", "question": 1, "round_number": 1, "answer": answer,
                })
                self.assertEqual(response.status_code, 302)
                self.assertEqual(urlsplit(response["Location"]).query, "notice=invalid_answer")
                response = self.client.post(review, {"step": "write", "question": 1, "answer": answer})
                self.assertEqual(response.status_code, 302)
                self.assertEqual(urlsplit(response["Location"]).query, "notice=invalid_answer")
                # correction answers too
                response = self.client.post(followup, {
                    "step": "correction_write", "question": 1, "round_number": 1, "answer": answer,
                })
                self.assertEqual(urlsplit(response["Location"]).query, "notice=invalid_answer")

    def test_answer_input_has_client_attributes_matching_the_server(self):
        self.login()
        html = self.start_check().content.decode()
        for attribute in (
            'maxlength="250"', 'inputmode="text"', 'autocomplete="off"', 'autocapitalize="none"',
            'autocorrect="off"', 'spellcheck="false"', "required",
        ):
            self.assertIn(attribute, html)


# --------------------------------------------------------------------------- login and password


class LoginPasswordInputTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.password = uuid4().hex
        cls.account = Account(id=uuid4(), username="login-input@example.test",
                              email="login-input@example.test", display_name="Ученик")
        cls.account.set_password(cls.password)
        cls.account.save(force_insert=True)
        with connection.cursor() as cursor:
            cursor.execute("insert into auth.users (id, email) values (%s, %s)", [cls.account.pk, cls.account.email])
            cursor.execute("insert into public.profiles (id, display_name, active) values (%s, 'Ученик', true)",
                           [cls.account.pk])
            cursor.execute("insert into public.user_roles (user_id, role) values (%s, 'student')", [cls.account.pk])

    def test_login_page_attributes(self):
        html = self.client.get(reverse("login")).content.decode()
        for attribute in ('type="text"', 'maxlength="254"', 'autocomplete="username"',
                          'autocapitalize="none"', 'spellcheck="false"', 'maxlength="128"',
                          'autocomplete="current-password"'):
            self.assertIn(attribute, html)

    def test_login_with_hostile_values_is_a_form_error_not_500(self):
        cases = [
            (f"a{NUL}b@example.test", "x"), ("a" * 10_000, "x"), (f"a{BIDI}b@example.test", "x"),
            (self.account.username, f"p{NUL}w"), (self.account.username, "x" * 5000),
            (self.account.username, "x" * 129), ("", ""),
        ]
        for username, password in cases:
            with self.subTest(username=username[:20], password_length=len(password)):
                response = self.client.post(reverse("login"), {"username": username, "password": password})
                self.assertEqual(response.status_code, 200)
                self.assertFalse(response.wsgi_request.user.is_authenticated)

    def test_overlong_password_is_rejected_before_hashing(self):
        with patch.object(Account, "check_password", side_effect=AssertionError("hashed")), \
                patch("django.contrib.auth.backends.ModelBackend.authenticate",
                      side_effect=AssertionError("authenticate called")):
            response = self.client.post(
                reverse("login"), {"username": self.account.username, "password": "x" * 129},
            )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors["password"])

    def test_password_of_128_characters_is_not_rejected_for_length(self):
        response = self.client.post(
            reverse("login"), {"username": self.account.username, "password": "x" * 128},
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("password", response.context["form"].errors)

    def test_valid_login_still_works(self):
        response = self.client.post(
            reverse("login"), {"username": self.account.username, "password": self.password},
        )
        self.assertEqual(response.status_code, 302)

    def test_password_change_length_cap_and_attributes(self):
        self.assertTrue(self.client.login(username=self.account.username, password=self.password))
        page = self.client.get(reverse("password")).content.decode()
        self.assertEqual(page.count('maxlength="128"'), 3)
        for old, new in ((self.password, "x" * 129), ("y" * 129, "z" * 20), (f"p{NUL}", "z" * 20)):
            with self.subTest(old=old[:5], new=new[:5]):
                response = self.client.post(
                    reverse("password"), {"old_password": old, "new_password1": new, "new_password2": new},
                )
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context["form"].errors)
        new = "Zq" + uuid4().hex + uuid4().hex[:28]  # 62 characters
        response = self.client.post(
            reverse("password"),
            {"old_password": self.password, "new_password1": new, "new_password2": new},
        )
        self.assertEqual(response.status_code, 302)


# --------------------------------------------------------------------------- focus API


class FocusApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        test_account.AccountTests.setUpTestData.__func__(cls)

    login = test_account.AccountTests.login

    @staticmethod
    def payload(**overrides):
        start = datetime.now(timezone.utc) - timedelta(seconds=5)
        body = {
            "session_kind": "check", "session_id": str(uuid4()), "round_number": 0, "question": 1,
            "phase": "question", "signal": "window_blur",
            "started_at": start.isoformat(), "ended_at": (start + timedelta(seconds=2)).isoformat(),
            "duration_ms": 2000, "client_event_id": uuid4().hex,
        }
        body.update(overrides)
        return body

    def post(self, payload=None, raw=None):
        data = raw if raw is not None else json.dumps(payload)
        return self.client.post("/api/sessions/events", data=data, content_type="application/json")

    def assert_400(self, response):
        self.assertEqual(response.status_code, 400, response.content[:200])

    def assert_reaches_database(self, response):
        # A random session id is not the caller's: SQL raises 42501 -> 403. Anything but 400/500.
        self.assertEqual(response.status_code, 403, response.content[:200])

    def test_audit_500s_are_400s(self):
        self.login()
        for name, response in {
            "nul in client_event_id": self.post(self.payload(client_event_id=f"a{NUL}b")),
            "question 2**31": self.post(self.payload(question=2**31)),
            "question 1e10": self.post(self.payload(question=10_000_000_000)),
            "round_number 2**31": self.post(self.payload(round_number=2**31)),
            "offset +23:59": self.post(self.payload(
                started_at="2026-12-11T00:00:00+23:59", ended_at="2026-12-11T00:00:00+23:59")),
            "deep nesting": self.post(raw=b"[" * 100_000),
            "huge number": self.post(raw=b'{"a":' + b"9" * 5000 + b"}"),
        }.items():
            with self.subTest(case=name):
                self.assert_400(response)

    def test_counters_are_capped_at_100000(self):
        self.login()
        self.assert_reaches_database(self.post(self.payload(question=100_000, round_number=100_000)))
        self.assert_400(self.post(self.payload(question=100_001)))
        self.assert_400(self.post(self.payload(round_number=100_001)))
        self.assert_400(self.post(self.payload(question=-1)))

    def test_client_event_id_length_and_characters(self):
        self.login()
        self.assert_reaches_database(self.post(self.payload(client_event_id="a" * 120)))
        self.assert_400(self.post(self.payload(client_event_id="a" * 121)))
        self.assert_400(self.post(self.payload(client_event_id="   ")))
        self.assert_400(self.post(self.payload(client_event_id=f"a{BIDI}")))
        self.assert_400(self.post(self.payload(client_event_id="a\x07")))

    def test_timestamp_window_offsets_and_span(self):
        self.login()
        now = datetime.now(timezone.utc)

        def stamps(start, end):
            return {"started_at": start.isoformat(), "ended_at": end.isoformat()}

        for hours, minutes, accepted in ((14, 0, True), (14, 1, False), (-14, 0, True)):
            zone = timezone(timedelta(hours=hours, minutes=minutes if hours > 0 else -minutes))
            start = (now - timedelta(minutes=5)).astimezone(zone)
            with self.subTest(offset=(hours, minutes)):
                response = self.post(self.payload(
                    started_at=start.isoformat(), ended_at=(start + timedelta(seconds=1)).isoformat()))
                if accepted:
                    self.assert_reaches_database(response)
                else:
                    self.assert_400(response)
        self.assert_400(self.post(self.payload(**stamps(datetime(2019, 12, 31, tzinfo=timezone.utc),
                                                        datetime(2019, 12, 31, 0, 0, 1, tzinfo=timezone.utc)))))
        self.assert_400(self.post(self.payload(
            started_at="0001-01-01T00:00:00+00:00", ended_at="9999-12-31T00:00:00+00:00")))
        self.assert_400(self.post(self.payload(**stamps(now, now + timedelta(days=2)))))
        self.assert_400(self.post(self.payload(**stamps(now - timedelta(seconds=86402), now - timedelta(seconds=1)))))
        self.assert_reaches_database(self.post(self.payload(
            **stamps(now - timedelta(seconds=86399), now - timedelta(seconds=1)))))

    def test_body_size_cap(self):
        self.login()
        self.assert_400(self.post(raw=b'{"client_event_id":"' + b"x" * 70_000 + b'"}'))

    def test_pronunciation_form_numbers_are_strict_ascii_digits(self):
        self.login()
        base = {"session_kind": "check", "session_id": str(uuid4()), "round_number": "0", "question": "1"}
        for field, bad in (("question", "1abc"), ("question", " 1"), ("question", ARABIC_THREE),
                           ("question", "2147483648"), ("question", "+1"), ("round_number", "-1"),
                           ("round_number", "1" * 11)):
            with self.subTest(field=field, value=bad):
                response = self.client.post("/api/sessions/pronunciation", {**base, field: bad})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"], "invalid_payload")
        for field, bad in (("unavailable_reason", f"a{NUL}"), ("unavailable_reason", f"a{BIDI}"),
                           ("mock_hint", f"a{NUL}"), ("mock_hint", "x" * 81)):
            with self.subTest(field=field):
                response = self.client.post("/api/sessions/pronunciation", {**base, field: bad})
                self.assertEqual(response.status_code, 400)
        response = self.client.post("/api/sessions/pronunciation", {**base, "question": "2147483647"})
        self.assertNotEqual(response.status_code, 400)
        self.assertLess(response.status_code, 500)


# --------------------------------------------------------------------------- API v1


class ApiV1InputTests(TestCase):
    password = uuid4().hex

    @classmethod
    def setUpTestData(cls):
        cls.account = Account(id=uuid4(), username="v1-input@example.test",
                              email="v1-input@example.test", display_name="Ученик")
        cls.account.set_password(cls.password)
        cls.account.save(force_insert=True)
        with connection.cursor() as cursor:
            cursor.execute("insert into auth.users (id, email) values (%s, %s)", [cls.account.pk, cls.account.email])
            cursor.execute("insert into public.profiles (id, display_name, active) values (%s, 'Ученик', true)",
                           [cls.account.pk])
            cursor.execute("insert into public.user_roles (user_id, role) values (%s, 'student')", [cls.account.pk])
        cls.target = str(uuid4())

    def setUp(self):
        self.assertTrue(self.client.login(username=self.account.username, password=self.password))

    def post(self, path, body):
        data = body if isinstance(body, (bytes, str)) else json.dumps(body)
        return self.client.post(f"/api/sessions/{self.target}/{path}", data=data, content_type="application/json")

    @staticmethod
    def answer(**overrides):
        body = {"session_kind": "check", "round_number": 0, "client_event_id": uuid4().hex,
                "question": 1, "step": "write", "answer": "word"}
        body.update(overrides)
        return body

    def test_answers_audit_500s_are_400s(self):
        for name, body in {
            "nul answer": self.answer(answer=f"a{NUL}b"),
            "nul client_event_id": self.answer(client_event_id=f"a{NUL}"),
            "question 2**31": self.answer(question=2**31),
            "question 1e40": self.answer(question=1e40),
            "round_number 2**31": self.answer(round_number=2**31),
            "round_number 1e40": self.answer(round_number=1e40),
            "bidi answer": self.answer(answer=f"a{BIDI}"),
            "answer 251": self.answer(answer="a" * 251),
        }.items():
            with self.subTest(case=name):
                response = self.post("answers", body)
                self.assertEqual(response.status_code, 400, response.content[:200])
                self.assertEqual(response.json(), {"error": "invalid_payload"})

    def test_answers_bad_json_is_400(self):
        for name, raw in {"deep": b"[" * 100_000, "huge number": b'{"question":' + b"9" * 5000 + b"}",
                          "nan": b'{"question": NaN}', "empty": b"", "oversized": b'{"a":"' + b"x" * 70_000 + b'"}'}.items():
            with self.subTest(case=name):
                response = self.post("answers", raw)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json(), {"error": "invalid_json"})

    def test_answer_boundaries_reach_the_database(self):
        # A random session is not the caller's: 403 means validation let it through.
        for body in (self.answer(question=100_000, round_number=100_000), self.answer(answer="a" * 250),
                     self.answer(client_event_id="e" * 120), self.answer(answer="   ")):
            self.assertEqual(self.post("answers", body).status_code, 403)
        self.assertEqual(self.post("answers", self.answer(question=100_001)).status_code, 400)
        self.assertEqual(self.post("answers", self.answer(round_number=100_001)).status_code, 400)
        self.assertEqual(self.post("answers", self.answer(client_event_id="e" * 121)).status_code, 400)

    def test_finish_round_number_bounds(self):
        for value in (2**31, 1e40, 100_001, -1):
            with self.subTest(round_number=value):
                response = self.post("finish", {"session_kind": "check", "round_number": value})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json(), {"error": "invalid_payload"})
        self.assertEqual(self.post("finish", {"session_kind": "check", "round_number": 100_000}).status_code, 403)

    def test_database_data_exception_becomes_400_invalid_payload(self):
        with patch("apps.api.v1.rpc", side_effect=InvalidInput("22003")):
            response = self.post("answers", self.answer())
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"error": "invalid_payload"})

    def test_teacher_report_unit_and_dates(self):
        base = f"/api/teacher/groups/{self.target}/report"
        for query in ("unit=%00", "unit=" + "a" * 121, "unit=a%07b", "from=0001-01-01", "to=9999-12-31",
                      "from=2019-12-31", "to=2101-01-01", "from=%D9%A2%D9%A0%D9%A2%D9%A6-01-01"):
            with self.subTest(query=query):
                response = self.client.get(f"{base}?{query}")
                self.assertEqual(response.status_code, 400, response.content[:200])
                self.assertEqual(response.json(), {"error": "invalid_filters"})
        for query in ("unit=" + "a" * 120, "from=2020-01-01&to=2100-12-31"):
            with self.subTest(query=query):
                response = self.client.get(f"{base}?{query}")
                self.assertNotEqual(response.status_code, 400)
                self.assertLess(response.status_code, 500)


# --------------------------------------------------------------------------- Telegram


@override_settings(TELEGRAM_WEBHOOK_SECRET="input-validation-secret")
class TelegramInputTests(TestCase):
    def post(self, body):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        return self.client.post(
            "/api/telegram/webhook", data=data, content_type="application/json",
            HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN="input-validation-secret",
        )

    @staticmethod
    def update(text, chat_id=8800123):
        return {"message": {"text": text, "chat": {"id": chat_id, "type": "private"}}}

    def test_huge_integer_in_json_is_400_not_500(self):
        response = self.post(b'{"message":{"text":"/start","chat":{"id":' + b"9" * 5000 + b"}}}")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"error": "invalid_json"})

    def test_deeply_nested_and_oversized_bodies_do_not_crash(self):
        self.assertEqual(self.post(b"[" * 30_000).status_code, 400)
        self.assertEqual(self.post(b"[" * 100_000).status_code, 413)
        self.assertEqual(self.post(b'{"a":"' + b"x" * 70_000 + b'"}').status_code, 413)

    def test_real_chat_ids_still_parse(self):
        self.assertEqual(self.post(self.update("hello", chat_id=9007199254740991)).status_code, 200)

    def test_code_must_be_exactly_12_hex_characters(self):
        for text in ("/start ABC12345678", "/start ABC1234567890", "/start " + "G" * 12, "/start ABCDEF12345Z",
                     "/start ABC12345", "/start " + "A" * 32, f"/start ABC12345678{NUL}"):
            with self.subTest(text=text):
                self.assertEqual(self.post(self.update(text)).json()["text"], BAD_CODE_TEXT)
        for text in ("/start " + "A" * 12, "/start 0123456789ab", "/START@Some_bot   abcdef012345  "):
            with self.subTest(text=text):
                # Well-formed but unknown: the database answers "not found or expired".
                self.assertEqual(self.post(self.update(text)).json()["text"], EXPIRED_CODE_TEXT)


# --------------------------------------------------------------------------- manager and teacher


class StaffInputTests(TestCase):
    _create_account = classmethod(test_staff.StaffPagesTests._create_account.__func__)
    _enroll = staticmethod(test_staff.StaffPagesTests._enroll)
    _insert_vocabulary = staticmethod(test_staff.StaffPagesTests._insert_vocabulary)
    login = test_staff.StaffPagesTests.login

    @classmethod
    def setUpTestData(cls):
        test_staff.StaffPagesTests.setUpTestData.__func__(cls)

    # manager: guardian form ------------------------------------------------------------

    def create_code(self, **fields):
        form = {"student_id": str(self.student.pk), "guardian_name": "Мария Ивановна", "guardian_phone": ""}
        form.update(fields)
        self.login(self.manager)
        response = self.client.post(reverse("manager_guardian_link"), form)
        self.assertEqual(response.status_code, 302)
        return self.client.session["manager_guardian_link_result"]

    def test_guardian_name_with_nul_bidi_digits_or_too_long_is_a_form_error(self):
        for name in (f"a{NUL}b", f"Мария{BIDI}", "Ali2", "😀", "А" * 81, "   ", "x\ny"):
            with self.subTest(name=name):
                flash = self.create_code(guardian_name=name)
                self.assertIn("error", flash)
                self.assertNotIn("code", flash)

    def test_guardian_name_boundary_80_is_accepted(self):
        flash = self.create_code(guardian_name="А" * 80)
        self.assertIn("code", flash, flash)
        flash = self.create_code(guardian_name="Anne-Marie O'Neil")
        self.assertIn("code", flash, flash)

    def test_guardian_phone_rules(self):
        for phone in (f"1{NUL}", "abc", "123456", "9" * 21, "+99890123456a", "12\x07345678"):
            with self.subTest(phone=phone):
                flash = self.create_code(guardian_phone=phone)
                self.assertIn("error", flash)
                self.assertNotIn("code", flash)
        for phone in ("1234567", "+998 90 123-45-67", "+" + "9" * 19, ""):
            with self.subTest(phone=phone):
                self.assertIn("code", self.create_code(guardian_phone=phone))

    def test_manager_dashboard_inputs_never_500(self):
        self.login(self.manager)
        for query in (f"q={NUL}", "q=" + "a" * 5000, "q=a%07b", "from=0001-01-01&to=9999-12-31",
                      "from=2019-12-31&to=2020-01-02", "from=2020-01-01&to=2101-01-01",
                      "from=%D9%A2%D9%A0%D9%A2%D9%A6-01-01&to=2026-12-31"):
            with self.subTest(query=query):
                response = self.client.get(f"{reverse('manager')}?{query}")
                self.assertEqual(response.status_code, 200)
        for query in ("from=0001-01-01&to=2026-12-01", "from=2019-12-31&to=2026-12-01",
                      "from=2026-12-01&to=2101-01-01"):
            with self.subTest(query=query):
                self.assertTrue(
                    self.client.get(f"{reverse('manager')}?{query}").context["invalid_period"], query,
                )
        page = self.client.get(f"{reverse('manager')}?from=2026-12-01&to=2026-12-10")
        self.assertFalse(page.context["invalid_period"])

    def test_manager_page_attributes(self):
        self.login(self.manager)
        debtors = self.client.get(reverse("manager")).content.decode()
        parents = self.client.get(reverse("manager_parents")).content.decode()
        for attribute in ('min="2020-01-01"', 'max="2100-12-31"', 'maxlength="80"', 'inputmode="search"'):
            with self.subTest(page="debtors", attribute=attribute):
                self.assertIn(attribute, debtors)
        for attribute in ('maxlength="80"', 'inputmode="tel"', 'autocomplete="tel"', 'maxlength="20"',
                          'pattern="\\+?[0-9][0-9 \\-]{5,18}[0-9]"'):
            with self.subTest(page="parents", attribute=attribute):
                self.assertIn(attribute, parents)

    # teacher ---------------------------------------------------------------------------

    def test_teacher_report_filters_never_500(self):
        self.login(self.teacher)
        url = reverse("teacher_group", args=[self.group_id])
        for query in ("unit=%00", "unit=" + "a" * 5000, "unit=a%07b", "from=0001-01-01&to=9999-12-31",
                      "from=2019-12-31&to=2020-01-02", "from=2020-01-01&to=2101-01-01"):
            with self.subTest(query=query):
                self.assertEqual(self.client.get(f"{url}?{query}").status_code, 200)
        for query in ("from=0001-01-01&to=2026-12-01", "from=2026-12-01&to=2101-01-01"):
            with self.subTest(query=query):
                self.assertTrue(self.client.get(f"{url}?{query}").context["invalid_period"])
        page = self.client.get(f"{url}?from=2020-01-01&to=2100-12-31")
        self.assertFalse(page.context["invalid_period"])
        html = page.content.decode()
        self.assertIn('min="2020-01-01"', html)
        self.assertIn('max="2100-12-31"', html)

    def finish_oral(self, note):
        self.login(self.teacher)
        url = reverse("teacher_oral", args=[self.group_id, self.student.pk])
        response = self.client.post(url, {"action": "start"})
        check_id = parse_qs(urlsplit(response["Location"]).query)["check"][0]
        with connection.cursor() as cursor:
            cursor.execute(
                "select position from public.oral_check_items where oral_check_id = %s order by position",
                [check_id],
            )
            positions = [row[0] for row in cursor.fetchall()]
        form = {"action": "finish", "check_id": check_id}
        for position in positions:
            form.update({
                f"result-{position}": "correct", f"pronunciation-{position}": "not_checked",
                f"spelling-{position}": "not_checked", f"note-{position}": note,
            })
        response = self.client.post(url, form)
        self.assertEqual(response.status_code, 302)
        return parse_qs(urlsplit(response["Location"]).query).get("status", [""])[0]

    def test_oral_note_with_nul_is_status_invalid_not_500(self):
        self.assertEqual(self.finish_oral(f"a{NUL}b"), "invalid")

    def test_oral_note_control_chars_and_length(self):
        self.assertEqual(self.finish_oral("a\x07"), "invalid")
        self.assertEqual(self.finish_oral("я" * 301), "invalid")

    def test_oral_note_boundary_300_and_newline_are_saved(self):
        self.assertEqual(self.finish_oral("я" * 300), "saved")

    def test_oral_note_with_newline_is_saved(self):
        self.assertEqual(self.finish_oral("строка 1\nстрока 2"), "saved")


# --------------------------------------------------------------------------- admin


class AdminInputTests(TestCase):
    _create_account = classmethod(test_admin.AdminPagesTests._create_account.__func__)
    login = test_admin.AdminPagesTests.login
    _save_group_form = test_admin.AdminPagesTests._save_group_form

    @classmethod
    def setUpTestData(cls):
        test_admin.AdminPagesTests.setUpTestData.__func__(cls)

    def group_form(self, **overrides):
        return self._save_group_form(**{"start": "2026-12-14", **overrides})

    def new_group(self):
        with connection.cursor() as cursor:
            cursor.execute(
                "insert into public.groups (id, name, level, starts_on) values (%s, 'Календарная', 'Beginner', "
                "'2026-12-14') returning id", [uuid4()],
            )
            return cursor.fetchone()[0]

    def tashkent_today(self):
        with connection.cursor() as cursor:
            cursor.execute("select (now() at time zone 'Asia/Tashkent')::date")
            return cursor.fetchone()[0]

    # groups ---------------------------------------------------------------------------

    def test_group_text_fields_with_nul_or_control_are_field_errors(self):
        self.login(self.admin)
        for field in ("name", "level"):
            for bad in (f"a{NUL}b", f"a{BIDI}b", "a\x07", "a" * 121 if field == "name" else "a" * 61, " "):
                with self.subTest(field=field, bad=bad[:8]):
                    response = self.client.post(reverse("admin_groups"), self.group_form(**{field: bad}))
                    self.assertEqual(response.status_code, 200)
                    self.assertIn(field, response.context["errors"])

    def test_group_text_boundaries_are_saved(self):
        self.login(self.admin)
        response = self.client.post(
            reverse("admin_groups"), self.group_form(name="Н" * 120, level="L" * 60),
        )
        self.assertRedirects(response, f"{reverse('admin_groups')}?status=saved", fetch_redirect_response=False)

    def test_group_start_date_window(self):
        self.login(self.admin)
        for bad in ("0001-01-01", "9999-12-31", "2019-12-31", "2101-01-01", "2026-02-30", "２０２６-12-14"):
            with self.subTest(start=bad):
                response = self.client.post(reverse("admin_groups"), self.group_form(start=bad))
                self.assertEqual(response.status_code, 200)
                self.assertIn("start", response.context["errors"])
        for good in ("2020-01-01", "2100-12-31"):
            with self.subTest(start=good):
                response = self.client.post(
                    reverse("admin_groups"), self.group_form(start=good, name=f"Граница {good}"),
                )
                self.assertEqual(response.status_code, 302, response.content[:300])

    # calendar -------------------------------------------------------------------------

    def test_calendar_words_must_be_ascii_digits_in_range(self):
        self.login(self.admin)
        url = reverse("admin_group_calendar", args=[self.new_group()])
        for bad in (ARABIC_THREE, "٢٥", "0", "101", "-5", "1e2", "12.5", "9" * 5000, " ", "1_0", "+5"):
            with self.subTest(words=bad[:6]):
                response = self.client.post(url, {"mode": "settings", "words": bad, "weekdays": ["1"]})
                self.assertEqual(response.status_code, 200)
                self.assertIn("words", response.context["errors"])
        for good in ("1", "100"):
            with self.subTest(words=good):
                response = self.client.post(url, {"mode": "settings", "words": good, "weekdays": ["1", "5"]})
                self.assertEqual(response.status_code, 302)
        for bad in (["٣"], ["0"], ["6"], ["x"]):
            with self.subTest(weekdays=bad):
                response = self.client.post(url, {"mode": "settings", "words": "10", "weekdays": bad})
                self.assertEqual(response.status_code, 200)
                self.assertIn("weekdays", response.context["errors"])

    def test_pause_dates_reason_and_length(self):
        self.login(self.admin)
        url = reverse("admin_group_calendar", args=[self.new_group()])
        today = self.tashkent_today()
        first = today + timedelta(days=10)

        def pause(**overrides):
            form = {"mode": "pause", "first": first.isoformat(), "last": (first + timedelta(days=2)).isoformat(),
                    "reason": "Каникулы"}
            form.update(overrides)
            return self.client.post(url, form)

        for field, bad in (("first", "0001-01-01"), ("last", "9999-12-31"), ("first", "2019-12-31"),
                           ("last", "2101-01-01"), ("first", "２０２６-12-14"), ("reason", f"a{NUL}"),
                           ("reason", f"a{BIDI}"), ("reason", "a" * 121), ("reason", "   ")):
            with self.subTest(field=field, bad=bad[:8]):
                response = pause(**{field: bad})
                self.assertEqual(response.status_code, 200)
                self.assertIn(field, response.context["errors"])
        response = pause(last=(first + timedelta(days=366)).isoformat())
        self.assertIn("last", response.context["errors"])
        self.assertEqual(pause(last=(first + timedelta(days=365)).isoformat(), reason="я" * 120).status_code, 302)

    def test_calendar_from_parameter_never_500(self):
        self.login(self.admin)
        url = reverse("admin_group_calendar", args=[self.new_group()])
        for value in ("0001-01-01", "9999-12-01", "2019-12-31", "%00", "a" * 5000, "０１"):
            with self.subTest(value=value[:10]):
                self.assertEqual(self.client.get(f"{url}?from={value}").status_code, 200)

    # review settings ------------------------------------------------------------------

    def review_form(self, **overrides):
        form = {"action": "settings", "session_limit": "30", "short_minutes": "90", "day_two": "2",
                "day_week": "7", "day_month": "30", "day_extended": "60"}
        form.update(overrides)
        return form

    def test_review_numbers_must_be_ascii_digits_in_range(self):
        self.login(self.admin)
        url = reverse("admin_review")
        for field, bad in (("session_limit", "٢٥"), ("session_limit", "0"), ("session_limit", "101"),
                           ("short_minutes", "1440"), ("day_two", "٣"), ("day_extended", "366"),
                           ("session_limit", "-1"), ("session_limit", "9" * 5000), ("session_limit", "1_0"),
                           ("session_limit", "+5"), ("day_two", "10")):
            with self.subTest(field=field, bad=bad[:6]):
                response = self.client.post(url, self.review_form(**{field: bad}))
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context["errors"])
        response = self.client.post(url, self.review_form(
            session_limit="100", short_minutes="1439", day_two="1", day_week="2", day_month="3", day_extended="365"))
        self.assertRedirects(response, f"{url}?status=saved", fetch_redirect_response=False)
        response = self.client.post(url, self.review_form(session_limit="1", short_minutes="1"))
        self.assertRedirects(response, f"{url}?status=saved", fetch_redirect_response=False)

    def test_review_mapping_level_nul_control_and_length(self):
        self.login(self.admin)
        url = reverse("admin_review")
        for bad in (f"a{NUL}b", f"a{BIDI}", "a" * 61):
            with self.subTest(level=bad[:8]):
                response = self.client.post(url, {"action": "mapping", "level": [bad], "cefr": ["A1"]})
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context["mapping_error"])
        response = self.client.post(url, {"action": "mapping", "level": ["L" * 60], "cefr": ["A1"]})
        self.assertRedirects(response, f"{url}?status=mapping_saved", fetch_redirect_response=False)

    def test_admin_pages_have_client_limits(self):
        self.login(self.admin)
        group_html = self.client.get(reverse("admin_groups")).content.decode()
        for attribute in ('min="2020-01-01"', 'max="2100-12-31"', 'maxlength="120"', 'maxlength="60"'):
            self.assertIn(attribute, group_html)
        review_html = self.client.get(reverse("admin_review")).content.decode()
        for attribute in ('inputmode="numeric"', 'pattern="[0-9]*"', 'step="1"', 'maxlength="60"'):
            self.assertIn(attribute, review_html)
        calendar_html = self.client.get(reverse("admin_group_calendar", args=[self.new_group()])).content.decode()
        for attribute in ('min="2020-01-01"', 'max="2100-12-31"', 'inputmode="numeric"', 'maxlength="120"'):
            self.assertIn(attribute, calendar_html)


class VocabularyCellInputTests(SimpleTestCase):
    def test_unsafe_characters_and_new_field_limits_are_row_errors(self):
        from io import BytesIO

        from openpyxl import Workbook

        from apps.dictionary.vocabulary_xlsx import VOCABULARY_HEADERS, read_vocabulary

        def read(**overrides):
            row = {"Level": "Beginner", "Unit": "Unit 1", "Day": 1, "Word": "apple", "Translation": "яблоко",
                   "Word ID": "apple", "Sense ID": "primary"}
            row.update(overrides)
            workbook = Workbook()
            sheet = workbook.active
            sheet.append(VOCABULARY_HEADERS)
            sheet.append([row.get(header, "") for header in VOCABULARY_HEADERS])
            buffer = BytesIO()
            workbook.save(buffer)
            return read_vocabulary(buffer.getvalue())

        self.assertEqual(read()["errors"], [])
        for field, bad in (("Word", f"app{BIDI}le"), ("Word", "app\x85le"), ("Translation", "я\x85я"),
                           ("Part of Speech", "n" * 41), ("Definition", "d" * 501),
                           ("Example 1", "e" * 301), ("Example 2", "e" * 301)):
            with self.subTest(field=field, bad=bad[:6]):
                self.assertTrue(read(**{field: bad})["errors"])
        for field, good in (("Part of Speech", "n" * 40), ("Definition", "d\nd" + "d" * 497),
                            ("Example 1", "e" * 300), ("Example 2", "e" * 300)):
            with self.subTest(field=field):
                self.assertEqual(read(**{field: good})["errors"], [])


class CreateAdminNameTests(TestCase):
    def test_name_limits(self):
        for name in ("A" * 121, f"A{NUL}B", f"A{BIDI}B"):
            with self.subTest(name=name[:6]), self.assertRaises(CommandError):
                call_command("create_admin", "name-limits@example.test", name)
