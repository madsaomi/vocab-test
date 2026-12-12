import base64
import hashlib
import hmac
import os
import secrets
import uuid
from io import StringIO
from unittest.mock import patch

from django.core.management import CommandError, call_command
from django.db import connection, transaction
from django.db.utils import ProgrammingError
from django.test import Client, TestCase

from apps.accounts.models import Account

ROLE = "vocab_app"


def provision(password):
    out, err = StringIO(), StringIO()
    with patch.dict(os.environ, {"APP_DB_PASSWORD": password}):
        call_command("provision_db_roles", stdout=out, stderr=err)
    return out.getvalue() + err.getvalue()


def scram_matches(stored, password):
    # SCRAM-SHA-256$<iterations>:<salt>$<StoredKey>:<ServerKey>
    scheme, rest = stored.split("$", 1)
    params, keys = rest.split("$")
    iterations, salt = params.split(":")
    salted = hashlib.pbkdf2_hmac("sha256", password.encode(), base64.b64decode(salt), int(iterations))
    client_key = hmac.new(salted, b"Client Key", "sha256").digest()
    stored_key = base64.b64encode(hashlib.sha256(client_key).digest()).decode()
    return scheme == "SCRAM-SHA-256" and stored_key == keys.split(":")[0]


def role_row():
    with connection.cursor() as cursor:
        cursor.execute(
            "select rolsuper, rolbypassrls, rolcreatedb, rolcreaterole, rolreplication, rolcanlogin, "
            "rolinherit, rolpassword from pg_authid where rolname = %s",
            [ROLE],
        )
        return cursor.fetchone()


class ProvisionDbRolesTests(TestCase):
    def test_role_has_contract_attributes_and_memberships(self):
        provision(secrets.token_urlsafe(24))
        superuser, bypass, createdb, createrole, replication, login, inherit, _ = role_row()
        self.assertEqual(
            (superuser, bypass, createdb, createrole, replication, login, inherit),
            (False, False, False, False, False, True, False),
        )
        with connection.cursor() as cursor:
            cursor.execute(
                "select r.rolname from pg_auth_members m join pg_roles r on r.oid = m.roleid "
                "join pg_roles u on u.oid = m.member where u.rolname = %s order by 1",
                [ROLE],
            )
            self.assertEqual([n for (n,) in cursor.fetchall()], ["anon", "authenticated", "service_role"])
            cursor.execute(
                "select count(*) from pg_class c join pg_roles r on r.oid = c.relowner where r.rolname = %s",
                [ROLE],
            )
            self.assertEqual(cursor.fetchone()[0], 0)

    def test_membership_options_are_explicit_and_extra_memberships_are_revoked(self):
        with connection.cursor() as cursor:
            cursor.execute("create role provision_extra_group nologin")
        provision(secrets.token_urlsafe(24))
        with connection.cursor() as cursor:
            cursor.execute("grant provision_extra_group to vocab_app with admin true")
        provision(secrets.token_urlsafe(24))
        with connection.cursor() as cursor:
            cursor.execute("select current_setting('server_version_num')::int")
            modern = cursor.fetchone()[0] >= 160000
            cursor.execute(
                "select r.rolname from pg_auth_members m join pg_roles r on r.oid = m.roleid "
                "join pg_roles u on u.oid = m.member where u.rolname = %s order by 1", [ROLE])
            self.assertEqual([n for (n,) in cursor.fetchall()], ["anon", "authenticated", "service_role"])
            if modern:
                cursor.execute(
                    "select m.inherit_option, m.set_option, m.admin_option from pg_auth_members m "
                    "join pg_roles u on u.oid = m.member where u.rolname = %s", [ROLE])
                self.assertEqual(set(cursor.fetchall()), {(False, True, False)})

    def test_rerun_is_idempotent_and_changes_password(self):
        first, second = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        provision(first)
        self.assertTrue(scram_matches(role_row()[-1], first))
        provision(first)
        self.assertTrue(scram_matches(role_row()[-1], first))
        provision(second)
        stored = role_row()[-1]
        self.assertTrue(scram_matches(stored, second))
        self.assertFalse(scram_matches(stored, first))
        with connection.cursor() as cursor:
            cursor.execute("select count(*) from pg_roles where rolname = %s", [ROLE])
            self.assertEqual(cursor.fetchone()[0], 1)
            cursor.execute("select count(*) from pg_policies where policyname = 'vocab_app_read'")
            self.assertEqual(cursor.fetchone()[0], 2)

    def test_rerun_repairs_attribute_drift(self):
        provision(secrets.token_urlsafe(24))
        with connection.cursor() as cursor:
            cursor.execute(f"alter role {ROLE} createdb createrole inherit")
        provision(secrets.token_urlsafe(24))
        _, _, createdb, createrole, _, _, inherit, _ = role_row()
        self.assertEqual((createdb, createrole, inherit), (False, False, False))

    def test_password_is_never_printed(self):
        password = secrets.token_urlsafe(24)
        output = provision(password)
        self.assertNotIn(password, output)
        self.assertIn(ROLE, output)

    def test_short_password_is_rejected(self):
        with patch.dict(os.environ, {"APP_DB_PASSWORD": "short"}):
            with self.assertRaises(CommandError):
                call_command("provision_db_roles", stdout=StringIO())

    def test_grants_are_narrow(self):
        provision(secrets.token_urlsafe(24))
        allowed = [
            ("public.django_session", "delete"), ("public.student_port_account", "select"),
            ("auth.sessions", "insert"), ("auth.sessions", "delete"),
        ]
        denied = [
            ("auth.users", "select"), ("auth.sessions", "update"), ("private.app_secrets", "select"),
            ("private.login_attempts", "select"), ("public.profiles", "insert"),
            ("public.profiles", "update"), ("public.user_roles", "insert"),
            ("public.assignments", "select"), ("public.student_port_account", "delete"),
            ("public.student_port_account", "insert"), ("public.django_migrations", "select"),
        ]
        with connection.cursor() as cursor:
            for table, privilege in allowed:
                cursor.execute("select has_table_privilege(%s, %s, %s)", [ROLE, table, privilege])
                self.assertTrue(cursor.fetchone()[0], (table, privilege))
            for table, privilege in denied:
                cursor.execute("select has_table_privilege(%s, %s, %s)", [ROLE, table, privilege])
                self.assertFalse(cursor.fetchone()[0], (table, privilege))
            cursor.execute("select has_column_privilege(%s, 'public.profiles', 'display_name', 'select')", [ROLE])
            self.assertFalse(cursor.fetchone()[0])
            # Account UPDATE is column-level: only password and last_login, not the table.
            cursor.execute("select has_table_privilege(%s, 'public.student_port_account', 'update')", [ROLE])
            self.assertFalse(cursor.fetchone()[0])
            cursor.execute(
                "select a.attname from pg_attribute a where a.attrelid = 'public.student_port_account'::regclass "
                "and a.attnum > 0 and not a.attisdropped and has_column_privilege(%s, a.attrelid, a.attnum, 'UPDATE') "
                "order by 1", [ROLE])
            self.assertEqual([name for (name,) in cursor.fetchall()], ["last_login", "password"])

    def test_login_queries_work_as_the_app_role(self):
        provision(secrets.token_urlsafe(24))
        account = Account(id=uuid.uuid4(), username="prov@example.test", email="prov@example.test",
                          display_name="Prov")
        account.save(force_insert=True)
        with connection.cursor() as cursor:
            cursor.execute("insert into auth.users (id, email) values (%s, %s)", [account.pk, account.email])
            cursor.execute("insert into public.profiles (id, display_name, active) values (%s, 'Prov', true)",
                           [account.pk])
            cursor.execute("insert into public.user_roles (user_id, role) values (%s, 'student')", [account.pk])
            cursor.execute(f"set local role {ROLE}")
            try:
                cursor.execute("select active from public.profiles where id = %s", [account.pk])
                self.assertEqual(cursor.fetchall(), [(True,)])
                cursor.execute("select role::text from public.user_roles where user_id = %s", [account.pk])
                self.assertEqual(cursor.fetchall(), [("student",)])
                cursor.execute("select private.login_blocked('k', 5, interval '1 minute')")
                self.assertFalse(cursor.fetchone()[0])
                cursor.execute("select private.register_login_failure('k')")
                with self.assertRaises(ProgrammingError), transaction.atomic():
                    cursor.execute("select email from auth.users")
                cursor.execute("set local role authenticated")
                cursor.execute("set local role service_role")
            finally:
                cursor.execute("reset role")


class CreateAdminTests(TestCase):
    email = "first.admin@example.test"

    def run_command(self, password, name="Главный администратор"):
        out = StringIO()
        with patch.dict(os.environ, {"CREATE_ADMIN_PASSWORD": password}):
            call_command("create_admin", self.email, name, stdout=out, stderr=out)
        return out.getvalue()

    def counts(self):
        with connection.cursor() as cursor:
            cursor.execute("select count(*) from auth.users where email = %s", [self.email])
            users = cursor.fetchone()[0]
            cursor.execute(
                "select count(*) from public.user_roles r join auth.users u on u.id = r.user_id "
                "where u.email = %s and r.role = 'admin'", [self.email])
            roles = cursor.fetchone()[0]
            cursor.execute("select count(*) from public.profiles p join auth.users u on u.id = p.id "
                           "where u.email = %s and p.active", [self.email])
            profiles = cursor.fetchone()[0]
        return users, profiles, roles, Account.objects.filter(username=self.email).count()

    def test_creates_working_admin_and_is_idempotent(self):
        first, second = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        output = self.run_command(first)
        self.assertNotIn(first, output)
        self.assertEqual(self.counts(), (1, 1, 1, 1))
        self.assertTrue(Client().login(username=self.email, password=first))
        account = Account.objects.get(username=self.email)
        self.assertTrue(account.has_role("admin"))
        self.assertNotIn(account.password.split("$")[-1], output)

        output = self.run_command(second)
        self.assertNotIn(second, output)
        self.assertEqual(self.counts(), (1, 1, 1, 1))
        self.assertFalse(Client().login(username=self.email, password=first))
        self.assertTrue(Client().login(username=self.email, password=second))

    def test_reserved_student_address_cannot_become_admin(self):
        self.email = "student-042@students.invalid"
        with self.assertRaises(CommandError):
            self.run_command(secrets.token_urlsafe(24))
        self.assertEqual(self.counts(), (0, 0, 0, 0))

    def test_weak_password_and_bad_email_are_rejected(self):
        with self.assertRaises(CommandError):
            self.run_command("12345678")
        with patch.dict(os.environ, {"CREATE_ADMIN_PASSWORD": secrets.token_urlsafe(24)}):
            with self.assertRaises(CommandError):
                call_command("create_admin", "not-an-email", "Имя", stdout=StringIO())
        self.assertEqual(self.counts(), (0, 0, 0, 0))
