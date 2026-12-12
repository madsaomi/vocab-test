import os
from pathlib import Path

import psycopg
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from psycopg import sql as psql

# Matches 0002_legacy_schema.py: pg_cron is optional, guard the raw statement.
PG_CRON_STMT = "create extension if not exists pg_cron;"
PG_CRON_GUARD = (
    "do $$ begin create extension if not exists pg_cron; "
    "exception when others then null; end $$;"
)

COMPAT_DIR = Path(settings.BASE_DIR) / "database" / "compat"
# Project SQL lives in database/sql (functions, applied before the tests so they
# exist when the tests run) and tests/sql/project (project test files, run after
# the legacy tests/*.sql files).
PROJECT_SQL_DIR = Path(settings.BASE_DIR) / "database" / "sql"
PROJECT_SQL_TESTS_DIR = Path(settings.BASE_DIR) / "tests" / "sql" / "project"

# Synthetic fixtures the SQL tests assume exist (mirrors database/seeds/seed.sql): the five
# accounts and the DEV-ONLY pronunciation signing secret. Passwords are empty — the
# tests never sign in, they only reference these ids as foreign keys.
FIXTURES = """
insert into auth.users (
    id, instance_id, aud, role, email, encrypted_password, email_confirmed_at,
    created_at, updated_at, raw_app_meta_data, raw_user_meta_data
) values
    ('00000000-0000-4000-8000-000000000001', '00000000-0000-0000-0000-000000000000',
     'authenticated', 'authenticated', 'student-a@example.test', '', now(), now(), now(),
     '{"provider":"email","providers":["email"]}', '{}'),
    ('00000000-0000-4000-8000-000000000002', '00000000-0000-0000-0000-000000000000',
     'authenticated', 'authenticated', 'student-b@example.test', '', now(), now(), now(),
     '{"provider":"email","providers":["email"]}', '{}'),
    ('00000000-0000-4000-8000-000000000003', '00000000-0000-0000-0000-000000000000',
     'authenticated', 'authenticated', 'teacher@example.test', '', now(), now(), now(),
     '{"provider":"email","providers":["email"]}', '{}'),
    ('00000000-0000-4000-8000-000000000004', '00000000-0000-0000-0000-000000000000',
     'authenticated', 'authenticated', 'manager@example.test', '', now(), now(), now(),
     '{"provider":"email","providers":["email"]}', '{}'),
    ('00000000-0000-4000-8000-000000000005', '00000000-0000-0000-0000-000000000000',
     'authenticated', 'authenticated', 'admin@example.test', '', now(), now(), now(),
     '{"provider":"email","providers":["email"]}', '{}')
on conflict (id) do nothing;

insert into public.profiles (id, display_name, active) values
    ('00000000-0000-4000-8000-000000000001', 'Ученик А', true),
    ('00000000-0000-4000-8000-000000000002', 'Ученик Б', true),
    ('00000000-0000-4000-8000-000000000003', 'Преподаватель', true),
    ('00000000-0000-4000-8000-000000000004', 'Менеджер', true),
    ('00000000-0000-4000-8000-000000000005', 'Администратор', true)
on conflict (id) do nothing;

insert into public.user_roles (user_id, role) values
    ('00000000-0000-4000-8000-000000000001', 'student'),
    ('00000000-0000-4000-8000-000000000002', 'student'),
    ('00000000-0000-4000-8000-000000000003', 'teacher'),
    ('00000000-0000-4000-8000-000000000004', 'manager'),
    ('00000000-0000-4000-8000-000000000005', 'admin')
on conflict (user_id, role) do nothing;

insert into private.app_secrets (name, value) values
    ('pronunciation_signing_secret', 'dev-only-pronunciation-signing-secret-NOT-FOR-PRODUCTION')
on conflict (name) do nothing;
"""


def _prepare(sql: str) -> str:
    return sql.replace(PG_CRON_STMT, PG_CRON_GUARD)


def _first_line(exc: BaseException) -> str:
    text = str(exc)
    return text.splitlines()[0] if text else exc.__class__.__name__


class Command(BaseCommand):
    help = (
        "Apply compat + legacy migrations + database/sql to a throwaway database "
        "and run every tests/*.sql file followed by tests/sql/project/*.sql against "
        "it. Exits 1 if any test fails."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--keep",
            action="store_true",
            help="Keep the temporary database after the run for debugging.",
        )

    def handle(self, *args, **options):
        db = settings.DATABASES["default"]
        base = {
            "host": db["HOST"],
            "port": db["PORT"],
            "user": db["USER"],
            "password": db["PASSWORD"],
        }
        admin_db = db["NAME"]
        temp_name = f"vocab_sqltest_{os.getpid()}"

        legacy_dir = self._env_dir("LEGACY_MIGRATIONS_DIR")
        tests_dir = self._env_dir("LEGACY_SQL_TESTS_DIR")

        compat_files = sorted(COMPAT_DIR.glob("*.sql"))
        legacy_files = sorted(legacy_dir.glob("*.sql"))
        test_files = sorted(tests_dir.glob("*.sql"))
        project_sql_files = sorted(PROJECT_SQL_DIR.glob("*.sql"))
        project_test_files = sorted(PROJECT_SQL_TESTS_DIR.glob("*.sql"))
        if not compat_files and not legacy_files:
            raise CommandError("No compat/*.sql or legacy migration files found.")
        if not test_files:
            raise CommandError(f"No *.sql tests found in {tests_dir}")

        admin = psycopg.connect(dbname=admin_db, autocommit=True, **base)
        try:
            admin.execute(
                psql.SQL("create database {}").format(psql.Identifier(temp_name))
            )
            self.stdout.write(f"Created temporary database {temp_name}")

            try:
                with psycopg.connect(dbname=temp_name, autocommit=True, **base) as temp:
                    for path in compat_files:
                        temp.execute(path.read_text(encoding="utf-8-sig"))
                    for path in legacy_files:
                        temp.execute(_prepare(path.read_text(encoding="utf-8-sig")))
                    for path in project_sql_files:
                        temp.execute(path.read_text(encoding="utf-8-sig"))
                    temp.execute(FIXTURES)
            except Exception:
                self._drop(admin, temp_name)
                raise
            self.stdout.write(
                f"Applied {len(compat_files)} compat + {len(legacy_files)} migration files"
                f" + {len(project_sql_files)} project SQL files + fixtures"
            )

            failed = 0
            total = 0
            for path in test_files:
                total += 1
                try:
                    with psycopg.connect(dbname=temp_name, autocommit=True, **base) as conn:
                        conn.execute(path.read_text(encoding="utf-8-sig"))
                except Exception as exc:
                    failed += 1
                    self.stdout.write(
                        self.style.ERROR(f"FAIL {path.name}: {_first_line(exc)}")
                    )
                else:
                    self.stdout.write(f"PASS {path.name}")

            for path in project_test_files:
                total += 1
                try:
                    with psycopg.connect(dbname=temp_name, autocommit=True, **base) as conn:
                        conn.execute(path.read_text(encoding="utf-8-sig"))
                except Exception as exc:
                    failed += 1
                    self.stdout.write(
                        self.style.ERROR(f"FAIL {path.name}: {_first_line(exc)}")
                    )
                else:
                    self.stdout.write(f"PASS {path.name}")

            self.stdout.write(f"{total - failed} passed, {failed} failed")
            if options["keep"]:
                self.stdout.write(f"Kept temporary database: {temp_name}")
            else:
                self._drop(admin, temp_name)
            if failed:
                raise SystemExit(1)
        finally:
            admin.close()

    def _env_dir(self, name: str) -> Path:
        value = os.environ.get(name)
        if not value:
            raise CommandError(
                f"{name} is not set. Set it to the read-only directory with the SQL "
                "files (in the container: /legacy/migrations or /legacy/tests)."
            )
        path = Path(value)
        if not path.is_dir():
            raise CommandError(f"{name} is not a directory: {value}")
        return path

    def _drop(self, admin, name: str) -> None:
        # The temporary database must have no open connections.
        admin.execute(
            psql.SQL("drop database {} with (force)").format(psql.Identifier(name))
        )
