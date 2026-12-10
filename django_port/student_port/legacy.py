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
                raise StateConflict from exc
        raise
