from uuid import uuid4

from asgiref.sync import async_to_sync
from django.db import connection, transaction
from django.test import TransactionTestCase
from django.test.utils import CaptureQueriesContext

from apps.core.db import rpc_sync

from .test_skeptic_redesign import SkepticBase


class HomeQueryTests(SkepticBase):
    def test_student_home_loads_account_and_roles_once(self):
        self.login(self.s_lesson, client=self.async_client)
        with CaptureQueriesContext(connection) as queries:
            page = async_to_sync(self.async_client.get)("/")

        self.assertContains(page, "Сегодня")
        self.assertTrue(page.context["has_dashboard"])
        sql = [query["sql"].lower() for query in queries]
        self.assertEqual(sum('from "student_port_account"' in q for q in sql), 1)
        self.assertEqual(sum("from public.user_roles" in q for q in sql), 1)


class RpcIsolationTests(TransactionTestCase):
    def setUp(self):
        # Observe the actual PostgreSQL identity without changing student data.
        with connection.cursor() as cursor:
            cursor.execute("""
                create function public.test_rpc_identity() returns jsonb language sql as $$
                    select jsonb_build_array(pg_backend_pid(), current_user,
                        current_setting('request.jwt.claims')::jsonb ->> 'sub',
                        current_setting('request.jwt.claims')::jsonb ->> 'session_id')
                $$
            """)
            cursor.execute("grant execute on function public.test_rpc_identity() to authenticated")
        self.addCleanup(self.drop_probe)

    def drop_probe(self):
        with connection.cursor() as cursor:
            cursor.execute("drop function public.test_rpc_identity()")

    def identity(self):
        with connection.cursor() as cursor:
            cursor.execute("""
                select pg_backend_pid(), current_user,
                       coalesce(current_setting('request.jwt.claims', true), '')
            """)
            return cursor.fetchone()

    def test_outermost_rpc_reuses_connection_without_manual_resets_or_leaks(self):
        original = self.identity()
        for _ in range(2):
            user, session = uuid4(), uuid4()
            with CaptureQueriesContext(connection) as queries:
                result = rpc_sync(user, session, "test_rpc_identity")
            self.assertEqual(result, [original[0], "authenticated", str(user), str(session)])
            self.assertEqual(self.identity(), original)
            self.assertFalse(any("current_setting('role')" in q["sql"] for q in queries))

    def test_nested_rpc_restores_callers_claims_and_role(self):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("select set_config('request.jwt.claims', '{}', true)")
            original = self.identity()
            user, session = uuid4(), uuid4()
            result = rpc_sync(user, session, "test_rpc_identity")
            self.assertEqual(result, [original[0], "authenticated", str(user), str(session)])
            self.assertEqual(self.identity(), original)
