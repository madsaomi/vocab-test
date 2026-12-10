import re
from datetime import date
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.http import Http404
from django.middleware.csrf import get_token
from django.test import Client, RequestFactory, SimpleTestCase, TestCase
from django.urls import resolve
from psycopg.errors import InvalidParameterValue, lookup

from student_port.legacy import RateLimited
from student_port.models import Account


class OpenApiTests(SimpleTestCase):
    def test_document_is_json_and_all_contract_paths_resolve(self):
        response = self.client.get("/api/v1/openapi.json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Content-Type"], "application/json")
        document = response.json()
        self.assertEqual(document["openapi"], "3.0.3")
        self.assertIn("/api/me", document["paths"])
        for route in document["paths"]:
            with self.subTest(route=route):
                concrete = re.sub(r"\{[^{}]+\}", str(uuid4()), route)
                self.assertTrue(callable(resolve(concrete).func))


class ApiV1Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.account = Account.objects.create(
            id=uuid4(),
            username="api-v1@example.test",
            email="api-v1@example.test",
            display_name="Ученик",
        )
        cls.target = str(uuid4())

    def login(self, client=None):
        # A real login needs auth.users, an active profile and a role: RevokedSessionMiddleware
        # signs out anyone without them, which would turn every authenticated case into 401.
        from django.db import connection

        with connection.cursor() as cursor:
            cursor.execute(
                "insert into auth.users (id, email) values (%s, %s) on conflict (id) do nothing",
                [self.account.pk, self.account.email],
            )
            cursor.execute(
                "insert into public.profiles (id, display_name, active) values (%s, %s, true) "
                "on conflict (id) do nothing",
                [self.account.pk, "Ученик"],
            )
            cursor.execute(
                "insert into public.user_roles (user_id, role) values (%s, 'student') on conflict do nothing",
                [self.account.pk],
            )
        client = client or self.client
        password = uuid4().hex
        self.account.set_password(password)
        self.account.save()
        self.assertTrue(client.login(username=self.account.username, password=password))

    def assert_api_json(self, response, status, expected):
        self.assertEqual(response.status_code, status)
        self.assertEqual(response.headers["Cache-Control"], "private, no-store")
        self.assertEqual(response.json(), expected)

    def test_anonymous_endpoints_return_401(self):
        paths = [
            "/api/me",
            "/api/me/today",
            f"/api/groups/{self.target}",
            f"/api/profiles/{self.target}",
            f"/api/teacher/groups/{self.target}/report",
        ]
        for url in paths:
            with self.subTest(url=url):
                self.assert_api_json(self.client.get(url), 401, {"error": "unauthorized"})
        for action in ("answers", "finish"):
            with self.subTest(action=action):
                response = self.client.post(
                    f"/api/sessions/{self.target}/{action}", "{", content_type="application/json",
                )
                self.assert_api_json(response, 401, {"error": "unauthorized"})

    def test_me_returns_only_account_fields_and_roles(self):
        self.login()
        with patch("student_port.api_v1.query", return_value=[{"role": "student"}]):
            response = self.client.get("/api/me")
        self.assert_api_json(response, 200, {
            "id": str(self.account.pk), "display_name": "Ученик", "roles": ["student"],
        })

    def test_directory_projects_columns_and_serializes_uuid_and_date(self):
        self.login()
        fixtures = {
            "groups": (
                {"id": self.account.pk, "name": "A", "level": "B1", "starts_on": date(2026, 12, 1)},
                {"id": str(self.account.pk), "name": "A", "level": "B1", "starts_on": "2026-12-01"},
                "select id, name, level, starts_on from public.groups where id = %s::uuid",
            ),
            "profiles": (
                {"id": self.account.pk, "display_name": "Ученик"},
                {"id": str(self.account.pk), "display_name": "Ученик"},
                "select id, display_name from public.profiles where id = %s::uuid",
            ),
        }
        for resource, (row, expected, sql) in fixtures.items():
            with self.subTest(resource=resource):
                with patch("student_port.api_v1.query", return_value=[row]) as query:
                    response = self.client.get(f"/api/{resource}/{self.account.pk}")
                self.assert_api_json(response, 200, expected)
                self.assertEqual(query.await_args.args[1:], (sql, [str(self.account.pk)]))

    def test_directory_returns_404_for_rows_hidden_by_rls(self):
        self.login()
        with patch("student_port.api_v1.query", return_value=[]):
            for resource in ("groups", "profiles"):
                with self.subTest(resource=resource):
                    response = self.client.get(f"/api/{resource}/{self.target}")
                    self.assert_api_json(response, 404, {"error": "not_found"})

    def test_teacher_report_returns_404_when_sql_denies_access(self):
        self.login()
        with patch("student_port.api_v1.rpc", side_effect=Http404):
            response = self.client.get(f"/api/teacher/groups/{self.target}/report")
        self.assert_api_json(response, 404, {"error": "not_found"})

    def test_teacher_report_passes_filters_and_preserves_json(self):
        self.login()
        learner = str(uuid4())
        data = {
            "group": {"id": self.target, "name": "A", "level": "B1"},
            "from_day": "2026-11-11",
            "to_day": "2026-12-10",
            "units": ["Unit 1"],
            "roster": [{"id": learner, "name": "Ученик"}],
            "students": [],
        }
        with patch("student_port.api_v1.rpc", return_value=data) as rpc:
            response = self.client.get(f"/api/teacher/groups/{self.target}/report", {
                "to": "2026-12-10", "learner": learner, "unit": "Unit 1", "status": "open",
            })
        self.assert_api_json(response, 200, data)
        self.assertEqual(rpc.await_args.args[1:], ("teacher_group_report",))
        self.assertEqual(rpc.await_args.kwargs, {
            "target": (self.target, "uuid"),
            "from_day": ("2026-11-11", "date"),
            "to_day": ("2026-12-10", "date"),
            "learner": (learner, "uuid"),
            "unit_name": "Unit 1",
            "assignment_status": "open",
        })

    def test_daily_work_passes_through_and_maps_rate_limit(self):
        self.login()
        data = {"today": "2026-12-10", "assignments": []}
        with patch("student_port.api_v1.rpc", return_value=data):
            response = self.client.get("/api/me/today")
        self.assert_api_json(response, 200, data)

        with patch("student_port.api_v1.rpc", side_effect=RateLimited(17)):
            response = self.client.get("/api/me/today")
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.headers["Retry-After"], "17")
        self.assertEqual(response.headers["Cache-Control"], "private, no-store")
        self.assertEqual(response.json()["error"], "rate_limited")
        self.assertTrue(response.json()["message"])

    def test_session_posts_require_csrf(self):
        client = Client(enforce_csrf_checks=True)
        self.login(client)
        bodies = {
            "answers": {"client_event_id": "event", "question": 1, "answer": "word"},
            "finish": {},
        }
        csrf_request = RequestFactory().get("/")
        token = get_token(csrf_request)
        secret = csrf_request.META["CSRF_COOKIE"]
        if settings.CSRF_USE_SESSIONS:
            session = client.session
            session["_csrftoken"] = secret
            session.save()
        else:
            client.cookies[settings.CSRF_COOKIE_NAME] = secret

        with patch("student_port.api_v1.rpc", return_value={"phase": "result"}) as rpc:
            for action, body in bodies.items():
                with self.subTest(action=action):
                    url = f"/api/sessions/{self.target}/{action}"
                    response = client.post(url, body, content_type="application/json")
                    self.assertEqual(response.status_code, 403)
                    response = client.post(
                        url, body, content_type="application/json",
                        HTTP_X_CSRFTOKEN=token,
                    )
                    self.assertEqual(response.status_code, 200)
            self.assertEqual(rpc.await_count, len(bodies))

    def test_answer_preserves_pronunciation_shape(self):
        self.login()
        data = {
            "session_id": self.target,
            "session_kind": "check",
            "round_number": 0,
            "question": 1,
            "phase": "pronunciation",
            "answer": "",
            "accepted": True,
            "replayed": False,
            "client_event_id": "event",
        }
        with patch("student_port.api_v1.rpc", return_value=data) as rpc:
            response = self.client.post(
                f"/api/sessions/{self.target.upper()}/answers",
                {"client_event_id": " event ", "question": 1.0, "step": "skip"},
                content_type="application/json",
            )
        self.assert_api_json(response, 200, data)
        self.assertEqual(rpc.await_args.args[1:], ("submit_session_answer",))
        self.assertEqual(rpc.await_args.kwargs, {
            "target": (self.target, "uuid"), "client_event_id": "event",
            "question": 1, "written": "", "session_kind": None,
            "round_number": None, "step": "skip",
        })

    def test_finish_accepts_empty_body_and_preserves_result_shape(self):
        self.login()
        data = {
            "session_id": self.target, "session_kind": "check", "phase": "result",
            "already_finished": True, "correct": 10, "total": 10,
            "required": 8, "passed": True, "missed": [],
        }
        with patch("student_port.api_v1.rpc", return_value=data) as rpc:
            response = self.client.post(
                f"/api/sessions/{self.target}/finish", "", content_type="application/json",
            )
        self.assert_api_json(response, 200, data)
        self.assertEqual(rpc.await_args.args[1:], ("finish_session",))
        self.assertEqual(rpc.await_args.kwargs, {
            "target": (self.target, "uuid"), "session_kind": None, "round_number": None,
        })

    def test_invalid_session_payloads_do_not_call_sql(self):
        self.login()
        cases = [
            ("answers", "{", "invalid_json"),
            ("answers", '{"question":NaN}', "invalid_json"),
            ("answers", '{"client_event_id":"x","question":true,"answer":""}', "invalid_payload"),
            ("answers", '{"client_event_id":"x","question":1,"step":"write","skip":true}', "invalid_payload"),
            ("finish", '{"round_number":null}', "invalid_payload"),
            ("finish", "[]", "invalid_payload"),
        ]
        with patch("student_port.api_v1.rpc") as rpc:
            for action, body, error in cases:
                with self.subTest(action=action, body=body):
                    response = self.client.post(
                        f"/api/sessions/{self.target}/{action}", body, content_type="application/json",
                    )
                    self.assert_api_json(response, 400, {"error": error})
        rpc.assert_not_awaited()

    def test_session_sql_errors_match_nextjs(self):
        self.login()
        # Driver diagnostics are present on server-generated errors. Mock their
        # shape here so the tests do not need to create PostgreSQL functions.
        from types import SimpleNamespace

        cases = [
            (Http404(), None, 403, "forbidden"),
            (InvalidParameterValue(), "22023", 400, "invalid_payload"),
            (InvalidParameterValue(), "P0409", 409, "session_incomplete"),
        ]
        for exc, sqlstate, status, error in cases:
            with self.subTest(status=status):
                diagnostics = SimpleNamespace(sqlstate=sqlstate, message_primary="unknown")
                with patch("student_port.api_v1.rpc", side_effect=exc), patch(
                    "student_port.api_v1._database_diagnostics", return_value=diagnostics,
                ):
                    response = self.client.post(
                        f"/api/sessions/{self.target}/finish", {}, content_type="application/json",
                    )
                self.assert_api_json(response, status, {"error": error})
