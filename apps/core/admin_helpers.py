import re
from datetime import date, datetime
from zoneinfo import ZoneInfo
from psycopg import Error as PsycopgError


TASHKENT = ZoneInfo("Asia/Tashkent")


UUID_RE = re.compile(r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$", re.IGNORECASE)


def _pg_error(exc):
    return exc.__cause__ or exc


def _sqlstate(exc):
    error = exc if isinstance(exc, PsycopgError) else exc.__cause__
    if isinstance(error, PsycopgError) and error.diag is not None:
        return error.diag.sqlstate
    return None


def _pg_message(exc):
    error = _pg_error(exc)
    diag = getattr(error, "diag", None)
    return getattr(diag, "message_primary", None)


def _date_label(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        parts = value.split("-")
    elif isinstance(value, (date, datetime)):
        parts = [str(value.year), str(value.month).zfill(2), str(value.day).zfill(2)]
    else:
        return str(value)
    return ".".join(reversed(parts)) if len(parts) == 3 else str(value)


def _datetime_label(value) -> str:
    if value is None:
        return ""
    local = value.astimezone(TASHKENT) if isinstance(value, datetime) and value.tzinfo else value
    if isinstance(local, datetime):
        return local.strftime("%d.%m.%Y, %H:%M")
    return _date_label(local)
