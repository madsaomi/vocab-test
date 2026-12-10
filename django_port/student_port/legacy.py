import json
import re
from typing import Any

from asgiref.sync import sync_to_async
from django.db import DatabaseError, connection, transaction
from django.http import Http404
from psycopg import Error
from psycopg.types.json import Jsonb


_IDENTIFIER = re.compile(r"[a-z_]+")
_PARAMETER_TYPES = frozenset({"uuid", "date"})


class RateLimited(Exception):
    def __init__(self, retry_after: int):
        self.retry_after = retry_after
        super().__init__(retry_after)


class StateConflict(Exception):
    pass


async def rpc(request, name: str, /, **params) -> Any:
    user = await request.auser()
    session_id = await request.session.aget("auth_session_id")
    if not user.is_authenticated or session_id is None:
        raise Http404
    return await sync_to_async(rpc_sync)(user.id, session_id, name, **params)


def rpc_sync(user_id, session_id, name: str, /, **params) -> Any:
    # Positional-only: SQL parameters such as session_id must not collide with these.
    if not _IDENTIFIER.fullmatch(name):
        raise ValueError("Invalid RPC function name")

    arguments = []
    values = []
    for parameter, value in params.items():
        if not _IDENTIFIER.fullmatch(parameter):
            raise ValueError("Invalid RPC parameter name")

        placeholder = "%s"
        if isinstance(value, tuple):
            value, parameter_type = value
            if parameter_type not in _PARAMETER_TYPES:
                raise ValueError("Unsupported RPC parameter type")
            placeholder += f"::{parameter_type}"

        arguments.append(f"{parameter} => {placeholder}")
        values.append(Jsonb(value) if isinstance(value, (dict, list)) else value)

    claims = json.dumps({
        "sub": str(user_id),
        "session_id": str(session_id),
        "role": "authenticated",
    })

    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "select current_setting('role'), "
                "current_setting('request.jwt.claims', true)"
            )
            previous_role, previous_claims = cursor.fetchone()
            cursor.execute("set local role authenticated")
            cursor.execute("select set_config('request.jwt.claims', %s, true)", [claims])
            cursor.execute(f"select public.{name}({', '.join(arguments)})", values)
            result = cursor.fetchone()[0]

            # Django can configure psycopg to return JSONB as text for ORM decoding.
            if cursor.description[0].type_code == 3802 and isinstance(result, str):
                result = json.loads(result)

            cursor.execute(
                "select set_config('request.jwt.claims', %s, true)",
                [previous_claims or ""],
            )
            cursor.execute("select set_config('role', %s, true)", [previous_role])
            return result
    except (DatabaseError, Error) as exc:
        error = exc if isinstance(exc, Error) else exc.__cause__
        if isinstance(error, Error):
            if error.diag.sqlstate == "42501":
                raise Http404 from exc
            if error.diag.sqlstate == "P0429":
                detail = error.diag.message_detail or ""
                match = re.search(r"(?:^|;)retry_after=(\d+)(?:;|$)", detail)
                if match:
                    raise RateLimited(int(match.group(1))) from exc
            if error.diag.sqlstate == "55000":
                raise StateConflict(error.diag.message_primary) from exc
        raise


async def query(request, sql: str, params: list | tuple = ()) -> list[dict]:
    """Run a read-only SELECT under the ``authenticated`` role so RLS matches Supabase.

    Next.js reached a few admin tables directly through PostgREST. The Django
    port calls this helper for those reads when no ``public.*`` function exists;
    everything else goes through :func:`rpc`. Each result row is a ``dict``.
    """
    user = await request.auser()
    session_id = await request.session.aget("auth_session_id")
    if not user.is_authenticated or session_id is None:
        raise Http404
    return await sync_to_async(query_sync)(user.id, session_id, sql, params)


def _build_rpc_arguments(params):
    arguments = []
    values = []
    for parameter, value in params.items():
        if not _IDENTIFIER.fullmatch(parameter):
            raise ValueError("Invalid RPC parameter name")

        placeholder = "%s"
        if isinstance(value, tuple):
            value, parameter_type = value
            if parameter_type not in _PARAMETER_TYPES:
                raise ValueError("Unsupported RPC parameter type")
            placeholder += f"::{parameter_type}"

        arguments.append(f"{parameter} => {placeholder}")
        values.append(Jsonb(value) if isinstance(value, (dict, list)) else value)
    return arguments, values


def _map_sql_error(exc):
    """Translate a database error into the typed exceptions :func:`rpc` raises."""
    error = exc if isinstance(exc, Error) else exc.__cause__
    if isinstance(error, Error):
        if error.diag.sqlstate == "42501":
            raise Http404 from exc
        if error.diag.sqlstate == "P0429":
            detail = error.diag.message_detail or ""
            match = re.search(r"(?:^|;)retry_after=(\d+)(?:;|$)", detail)
            if match:
                raise RateLimited(int(match.group(1))) from exc
        if error.diag.sqlstate == "55000":
            raise StateConflict(error.diag.message_primary) from exc
    raise exc


def service_rpc_sync(name: str, /, **params) -> Any:
    """Call public.<name>(...) as ``service_role`` without a user (SUPABASE_SERVICE_ROLE_KEY).

    Mirrors :func:`rpc_sync` but for the Telegram worker and webhook, which act on behalf of
    no signed-in user. ``confirm_telegram_guardian_link`` and ``record_notification_delivery``
    are scalar/void functions and are called through here.
    """
    if not _IDENTIFIER.fullmatch(name):
        raise ValueError("Invalid RPC function name")

    arguments, values = _build_rpc_arguments(params)
    claims = json.dumps({"role": "service_role"})

    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "select current_setting('role'), "
                "current_setting('request.jwt.claims', true)"
            )
            previous_role, previous_claims = cursor.fetchone()
            cursor.execute("set local role service_role")
            cursor.execute("select set_config('request.jwt.claims', %s, true)", [claims])
            cursor.execute(f"select public.{name}({', '.join(arguments)})", values)
            result = cursor.fetchone()[0]

            # Django can configure psycopg to return JSONB as text for ORM decoding.
            if cursor.description[0].type_code == 3802 and isinstance(result, str):
                result = json.loads(result)

            cursor.execute(
                "select set_config('request.jwt.claims', %s, true)",
                [previous_claims or ""],
            )
            cursor.execute("select set_config('role', %s, true)", [previous_role])
            return result
    except (DatabaseError, Error) as exc:
        _map_sql_error(exc)


def service_query_sync(sql: str, params: list | tuple = ()) -> list[dict]:
    """Run a SELECT under ``service_role`` (no user), returning rows as dicts.

    Used for set-returning functions such as ``claim_due_telegram_notifications``, whose rows
    :func:`rpc`-style scalar calls cannot flatten. Mirrors :func:`query_sync`.
    """
    if not sql.lstrip().lower().startswith("select"):
        raise ValueError("legacy.service_query_sync only runs SELECT statements")

    claims = json.dumps({"role": "service_role"})

    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "select current_setting('role'), "
                "current_setting('request.jwt.claims', true)"
            )
            previous_role, previous_claims = cursor.fetchone()
            cursor.execute("set local role service_role")
            cursor.execute("select set_config('request.jwt.claims', %s, true)", [claims])
            cursor.execute(sql, list(params))
            columns = [column[0] for column in cursor.description]
            rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
            cursor.execute(
                "select set_config('request.jwt.claims', %s, true)",
                [previous_claims or ""],
            )
            cursor.execute("select set_config('role', %s, true)", [previous_role])
            return rows
    except (DatabaseError, Error) as exc:
        _map_sql_error(exc)


def query_sync(user_id, session_id, sql: str, params: list | tuple = ()) -> list[dict]:
    if not sql.lstrip().lower().startswith("select"):
        raise ValueError("legacy.query only runs SELECT statements")

    claims = json.dumps({
        "sub": str(user_id),
        "session_id": str(session_id),
        "role": "authenticated",
    })

    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "select current_setting('role'), "
                "current_setting('request.jwt.claims', true)"
            )
            previous_role, previous_claims = cursor.fetchone()
            cursor.execute("set local role authenticated")
            cursor.execute("select set_config('request.jwt.claims', %s, true)", [claims])
            cursor.execute(sql, list(params))
            columns = [column[0] for column in cursor.description]
            rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
            cursor.execute(
                "select set_config('request.jwt.claims', %s, true)",
                [previous_claims or ""],
            )
            cursor.execute("select set_config('role', %s, true)", [previous_role])
            return rows
    except (DatabaseError, Error) as exc:
        error = exc if isinstance(exc, Error) else exc.__cause__
        if isinstance(error, Error):
            if error.diag.sqlstate == "42501":
                raise Http404 from exc
            if error.diag.sqlstate == "P0429":
                detail = error.diag.message_detail or ""
                match = re.search(r"(?:^|;)retry_after=(\d+)(?:;|$)", detail)
                if match:
                    raise RateLimited(int(match.group(1))) from exc
            if error.diag.sqlstate == "55000":
                raise StateConflict(error.diag.message_primary) from exc
        raise
