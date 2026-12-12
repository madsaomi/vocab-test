import os
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import ConnectionHandler, DatabaseError, connection, transaction

from config.settings import database_settings

ROLE = "vocab_app"
GRANTS_FILE = Path(__file__).resolve().parents[4] / "database" / "sql" / "provision" / "app_role_grants.sql"

# Runs on every start: creates the role if missing, then resets attributes and the password, so
# a rerun repairs drift and rotates the password. The password travels in a transaction-local
# setting, never in the statement text.
ROLE_SQL = """
do $$
declare
    app_role constant text := 'vocab_app';
    app_password text := current_setting('provision.app_password');
    other_role name;
begin
    if not exists (select 1 from pg_roles where rolname = app_role) then
        execute format('create role %I login', app_role);
    end if;
    execute format(
        'alter role %I with login nosuperuser nocreatedb nocreaterole noreplication nobypassrls '
        'noinherit connection limit -1 password %L', app_role, app_password);
    -- Drift repair: vocab_app may be a member of exactly anon, authenticated and service_role.
    for other_role in
        select r.rolname from pg_auth_members m
        join pg_roles r on r.oid = m.roleid
        join pg_roles u on u.oid = m.member
        where u.rolname = app_role and r.rolname not in ('anon', 'authenticated', 'service_role')
    loop
        execute format('revoke %I from %I', other_role, app_role);
    end loop;
    -- Membership only allows `set local role ...`. PostgreSQL 16+ stores the options per grant, so
    -- state them explicitly (a re-grant updates them): nothing inherited, SET allowed, no ADMIN.
    -- Older servers have no such options; there NOINHERIT on the role has the same effect.
    if current_setting('server_version_num')::int >= 160000 then
        execute format(
            'grant anon, authenticated, service_role to %I '
            'with inherit false, set true, admin false', app_role);
    else
        execute format('grant anon, authenticated, service_role to %I', app_role);
    end if;
end $$
"""


def verify_app_connection(database_url):
    """Connect with the web process URL and check it really is the unprivileged vocab_app role."""
    handler = ConnectionHandler({"default": database_settings(database_url)})
    app_connection = handler["default"]
    try:
        with app_connection.cursor() as cursor:
            cursor.execute(
                "select session_user, r.rolsuper, r.rolbypassrls from pg_roles r "
                "where r.rolname = session_user"
            )
            row = cursor.fetchone()
    except DatabaseError as exc:
        diag = getattr(exc.__cause__, "diag", None)
        detail = f" [{diag.sqlstate}]" if diag else ""
        raise CommandError(
            f"cannot connect with DATABASE_URL after provisioning ({type(exc).__name__}{detail})."
        ) from None
    finally:
        app_connection.close()
    if row is None or row[0] != ROLE or row[1] is not False or row[2] is not False:
        raise CommandError(
            f"DATABASE_URL must connect as {ROLE} without superuser or bypassrls; refusing to start."
        )


class Command(BaseCommand):
    """Create/update the least-privilege web role as the database owner.

    Run with DATABASE_URL pointing at the owner. The password comes from APP_DB_PASSWORD and is
    never printed. When APP_DATABASE_URL (the web process URL) is set, a real connection with it is
    verified after provisioning.
    """

    help = "Create or update the vocab_app web role and its grants (idempotent)."

    def handle(self, *args, **options):
        password = os.environ.get("APP_DB_PASSWORD", "")
        if len(password) < 16:
            raise CommandError("APP_DB_PASSWORD must be set and at least 16 characters.")

        grants = GRANTS_FILE.read_text(encoding="utf-8")
        try:
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute("select set_config('provision.app_password', %s, true)", [password])
                cursor.execute(ROLE_SQL)
                cursor.execute(grants)
        except Exception as exc:
            # Report only SQLSTATE and the primary message; never statement text or parameters.
            diag = getattr(exc.__cause__, "diag", None)
            detail = f" [{diag.sqlstate}] {diag.message_primary}" if diag else ""
            raise CommandError(f"provision_db_roles failed: {type(exc).__name__}{detail}") from None
        app_database_url = os.environ.get("APP_DATABASE_URL", "").strip()
        if app_database_url:
            verify_app_connection(app_database_url)
        self.stdout.write(f"provisioned role {ROLE}")
