from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.db import connection
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Account


class SecurityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.password = uuid4().hex
        cls.student = Account(
            id=uuid4(),
            username="security-student@example.test",
            email="security-student@example.test",
            display_name="Ученик",
        )
        cls.student.set_password(cls.password)
        cls.student.save(force_insert=True)
        with connection.cursor() as cursor:
            cursor.execute(
                "insert into auth.users (id, email) values (%s, %s)",
                [cls.student.pk, cls.student.email],
            )
            cursor.execute(
                "insert into public.profiles (id, display_name, active) values (%s, %s, true)",
                [cls.student.pk, cls.student.display_name],
            )
            cursor.execute(
                "insert into public.user_roles (user_id, role) values (%s, 'student')",
                [cls.student.pk],
            )

    def post_login(self, password, **extra):
        return self.client.post(
            reverse("login"),
            {"username": self.student.username, "password": password},
            **extra,
        )

    def login(self):
        response = self.post_login(self.password)
        self.assertRedirects(response, reverse("today"), fetch_redirect_response=False)

    def test_login_blocks_correct_password_after_five_failures(self):
        for _ in range(5):
            response = self.post_login("wrong-" + self.password, REMOTE_ADDR="192.0.2.1")
            self.assertEqual(response.status_code, 200)

        with patch("django.contrib.auth.forms.authenticate") as authenticate:
            response = self.post_login(self.password, REMOTE_ADDR="192.0.2.2")
        authenticate.assert_not_called()
        self.assertContains(
            response,
            "Слишком много попыток входа. Подождите 15 минут и попробуйте снова.",
            status_code=429,
        )
        self.assertNotIn("auth_session_id", self.client.session)

    def test_authenticated_dashboard_is_private_and_not_stored(self):
        self.login()
        response = self.client.get(reverse("today"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "private, no-store")

    def test_password_change_rejects_weak_password(self):
        self.login()
        response = self.client.post(reverse("password"), {
            "old_password": self.password,
            "new_password1": "password1234",
            "new_password2": "password1234",
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            response.context["form"].has_error("new_password2", "password_too_common")
        )
        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password(self.password))

    def test_oversized_question_and_round_redirect_without_calling_rpc(self):
        self.login()
        for view_name, field in (
            ("check", "question"),
            ("followup", "question"),
            ("followup", "round_number"),
            ("review_session", "question"),
        ):
            with self.subTest(view=view_name, field=field):
                url = reverse(view_name, args=[uuid4()])
                with patch("apps.learning.views.rpc") as rpc:
                    response = self.client.post(url, {"step": "write", field: "99999999999"})
                rpc.assert_not_called()
                self.assertRedirects(response, url, fetch_redirect_response=False)

    def test_login_sets_session_expiry_to_fourteen_days(self):
        self.login()
        with connection.cursor() as cursor:
            cursor.execute(
                "select created_at, not_after from auth.sessions where id = %s and user_id = %s",
                [self.client.session["auth_session_id"], self.student.pk],
            )
            created_at, not_after = cursor.fetchone()
        self.assertIsNotNone(not_after)
        self.assertEqual(not_after - created_at, timedelta(days=14))
