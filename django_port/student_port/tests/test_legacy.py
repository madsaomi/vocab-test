import uuid

from asgiref.sync import async_to_sync
from django.contrib.auth.hashers import make_password
from django.db import connection
from django.http import Http404
from django.test import RequestFactory, TestCase

from student_port.legacy import rpc
from student_port.models import Account


class LegacyIntegrationTests(TestCase):
    password = "fictional-test-password"

    @classmethod
    def create_account(cls, username, *, active=True):
        account_id = uuid.uuid4()
        with connection.cursor() as cursor:
            cursor.execute(
                "insert into auth.users (id, email) values (%s, %s)",
                [account_id, username],
            )
            cursor.execute(
                "insert into public.profiles (id, display_name, active) values (%s, %s, %s)",
                [account_id, username, active],
            )
            cursor.execute(
                "insert into public.user_roles (user_id, role) values (%s, 'student')",
                [account_id],
            )

        return Account.objects.create(
            id=account_id,
            username=username,
            email=username,
            display_name=username,
            password=make_password(cls.password, hasher="bcrypt"),
        )

    @classmethod
    def setUpTestData(cls):
        cls.student = cls.create_account("student@example.test")
        cls.other = cls.create_account("other@example.test")
        cls.inactive = cls.create_account("inactive@example.test", active=False)

    def login(self, account):
        self.assertTrue(self.client.login(
            username=account.username, password=self.password
        ))

    def request_for(self, account):
        self.login(account)
        request = RequestFactory().get("/")
        request.session = self.client.session

        async def auser():
            return account

        request.user = account
        request.auser = auser
        return request

    def test_login_creates_session_and_logout_removes_it(self):
        self.login(self.student)
        session_id = self.client.session["auth_session_id"]
        with connection.cursor() as cursor:
            cursor.execute(
                "select user_id, not_after from auth.sessions where id = %s",
                [session_id],
            )
            user_id, not_after = cursor.fetchone()
            self.assertEqual(user_id, self.student.id)
            self.assertIsNotNone(not_after)  # server-side session lifetime (14 days)

        self.client.logout()

        with connection.cursor() as cursor:
            cursor.execute("select 1 from auth.sessions where id = %s", [session_id])
            self.assertIsNone(cursor.fetchone())

    def test_daily_work_without_assignments(self):
        result = async_to_sync(rpc)(self.request_for(self.student), "my_daily_work")
        self.assertEqual(result["assignments"], [])
        self.assertIn("today", result)

    def test_read_assignment_check_for_another_student_returns_404(self):
        with connection.cursor() as cursor:
            cursor.execute(
                """
                insert into public.groups (name, level, starts_on)
                values ('Integration test', 'A1', current_date)
                returning id
                """
            )
            group_id = cursor.fetchone()[0]
            cursor.execute(
                "insert into public.enrollments (group_id, student_id) values (%s, %s)",
                [group_id, self.other.id],
            )
            cursor.execute(
                """
                insert into public.assignments
                    (student_id, group_id, assigned_on, study_day, deadline_at)
                values (%s, %s, current_date, 1, now() + interval '1 day')
                returning id
                """,
                [self.other.id, group_id],
            )
            assignment_id = cursor.fetchone()[0]

        request = self.request_for(self.student)
        with self.assertRaises(Http404):
            async_to_sync(rpc)(
                request, "read_assignment_check", target=(assignment_id, "uuid")
            )

    def test_inactive_profile_cannot_log_in(self):
        self.assertFalse(self.client.login(
            username=self.inactive.username, password=self.password
        ))
        with connection.cursor() as cursor:
            cursor.execute(
                "select 1 from auth.sessions where user_id = %s",
                [self.inactive.id],
            )
            self.assertIsNone(cursor.fetchone())
