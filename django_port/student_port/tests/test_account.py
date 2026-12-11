import json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4

from django.db import connection
from django.test import TestCase
from django.urls import reverse

from student_port.legacy import RateLimited, rpc_sync
from student_port.models import Account
from student_port.views import _decorate_progress


class AccountTests(TestCase):
    """Password change, focus telemetry API and the progress overview."""

    @classmethod
    def setUpTestData(cls):
        cls.password = uuid4().hex
        cls.student = Account(id=uuid4(), username="acct-student@example.test",
                              email="acct-student@example.test", display_name="Ученик",
                              student_login="student-042")
        cls.student.set_password(cls.password)
        cls.student.save(force_insert=True)
        with connection.cursor() as cursor:
            cursor.execute("insert into auth.users (id, email) values (%s, %s)",
                           [cls.student.pk, cls.student.email])
            cursor.execute("insert into public.profiles (id, display_name, active) values (%s, %s, true)",
                           [cls.student.pk, "Ученик"])
            cursor.execute("insert into public.user_roles (user_id, role) values (%s, 'student')",
                           [cls.student.pk])

    def login(self, client=None):
        client = client or self.client
        self.assertTrue(client.login(username=self.student.username, password=self.password))
        return client.session["auth_session_id"]

    def session_ids(self):
        with connection.cursor() as cursor:
            cursor.execute("select id from auth.sessions where user_id = %s", [self.student.pk])
            return {row[0] for row in cursor.fetchall()}

    # Password -------------------------------------------------------------

    def test_student_can_sign_in_with_short_login_and_existing_email(self):
        response = self.client.post(reverse("login"), {
            "username": "STUDENT-042", "password": self.password,
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.session["_auth_user_id"], str(self.student.pk))
        self.assertTrue(self.client_class().login(username=self.student.username, password=self.password))

    def test_staff_cannot_use_a_student_login(self):
        with connection.cursor() as cursor:
            cursor.execute("insert into public.user_roles (user_id, role) values (%s, 'teacher')", [self.student.pk])
        self.assertFalse(self.client.login(username=self.student.student_login, password=self.password))
        self.assertTrue(self.client.login(username=self.student.username, password=self.password))

    def test_password_change_keeps_current_session_and_signs_out_others(self):
        other_device = self.client_class()
        other_session = self.login(other_device)
        current = self.login()
        self.assertEqual({str(s) for s in self.session_ids()}, {str(other_session), str(current)})

        new_password = uuid4().hex
        response = self.client.post(reverse("password"), {
            "old_password": self.password, "new_password1": new_password, "new_password2": new_password,
        })
        self.assertRedirects(response, reverse("today"), fetch_redirect_response=False)
        self.assertEqual({str(s) for s in self.session_ids()}, {str(current)})
        self.assertEqual(self.client.get(reverse("today")).status_code, 200)
        # The other device is signed out by the revoked-session middleware.
        response = other_device.get(reverse("today"))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith(reverse("login")))
        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password(new_password))

    def test_password_change_rejects_short_password_and_wrong_old_password(self):
        self.login()
        response = self.client.post(reverse("password"), {
            "old_password": self.password, "new_password1": "short-pw", "new_password2": "short-pw",
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors)
        response = self.client.post(reverse("password"), {
            "old_password": "wrong-" + self.password, "new_password1": "x" * 16, "new_password2": "x" * 16,
        })
        self.assertEqual(response.status_code, 200)
        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password(self.password))

    # Focus telemetry ------------------------------------------------------

    def event(self, **overrides):
        start = datetime.now(timezone.utc)
        payload = {
            "session_kind": "check", "session_id": str(uuid4()), "round_number": 0, "question": 1,
            "phase": "question", "signal": "window_blur",
            "started_at": start.isoformat(), "ended_at": (start + timedelta(seconds=2)).isoformat(),
            "duration_ms": 2000, "client_event_id": uuid4().hex,
        }
        payload.update(overrides)
        return payload

    def post_event(self, payload, client=None):
        return (client or self.client).post("/api/sessions/events", data=json.dumps(payload),
                                            content_type="application/json")

    def test_focus_api_requires_login_and_valid_payload(self):
        self.assertEqual(self.post_event(self.event()).status_code, 401)
        self.login()
        self.assertEqual(self.post_event(self.event(signal="teleport")).status_code, 400)
        self.assertEqual(self.post_event(self.event(duration_ms=True)).status_code, 400)
        response = self.client.post("/api/sessions/events", data="{", content_type="application/json")
        self.assertEqual(response.status_code, 400)

    def test_focus_api_rejects_a_session_that_is_not_the_students(self):
        self.login()
        # A random check id is not the caller's: SQL raises 42501 and the API answers 403.
        self.assertEqual(self.post_event(self.event()).status_code, 403)

    def test_focus_api_enforces_csrf(self):
        client = self.client_class(enforce_csrf_checks=True)
        self.login(client)
        self.assertEqual(self.post_event(self.event(), client=client).status_code, 403)

    def test_focus_api_rate_limit_returns_429_with_retry_after(self):
        self.login()
        with patch("student_port.api.rpc", side_effect=RateLimited(17)):
            response = self.post_event(self.event())
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response["Retry-After"], "17")

    # Progress overview ----------------------------------------------------

    def test_progress_overview_is_empty_for_a_new_student_and_hidden_on_the_dashboard(self):
        session = self.login()
        data = rpc_sync(self.student.pk, session, "my_progress_overview")
        self.assertEqual([s["count"] for s in data["stages"]], [0, 0, 0, 0, 0])
        self.assertEqual(len(data["forecast"]), 7)
        self.assertEqual(len(data["activity"]), 84)
        self.assertEqual(data["streak"], 0)
        page = self.client.get(reverse("today"))
        self.assertNotContains(page, "Лестница интервалов")
        self.assertNotContains(page, "Прогноз повторений")
        self.assertNotContains(page, "Практика за 12 недель")

    def test_progress_decoration_scales_bars_and_labels_streak(self):
        decorated = _decorate_progress({
            "stages": [{"stage": 0, "label": "2 ч", "count": 3}],
            "mastered": 0,
            "forecast": [{"day": "2026-12-10", "count": 4}, {"day": "2026-12-11", "count": 2}],
            "activity": [{"day": "2026-12-09", "count": 0}, {"day": "2026-12-10", "count": 5}],
            "streak": 2,
        })
        self.assertEqual([d["height"] for d in decorated["forecast"]], [100, 50])
        self.assertEqual(decorated["forecast"][0]["label"], "сегодня")
        self.assertEqual(decorated["forecast"][1]["label"], "пт")
        self.assertEqual([c["level"] for c in decorated["activity"]], [0, 3])
        self.assertEqual(decorated["streak_label"], "2 дня подряд")
        self.assertTrue(decorated["has_words"])
