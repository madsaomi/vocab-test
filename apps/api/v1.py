"""Django session endpoints for the API v1 contract."""

import json
import re
from datetime import date, datetime, timedelta
from functools import wraps
from pathlib import Path
from zoneinfo import ZoneInfo

from asgiref.sync import sync_to_async
from django.conf import settings
from django.core.exceptions import RequestDataTooBig
from django.db import DatabaseError
from django.http import Http404, JsonResponse
from psycopg import Error as PsycopgError

from apps.api.views import SESSION_KINDS, _rate_limited
from apps.core.db import InvalidInput, RateLimited, StateConflict, query, rpc
from apps.core.validation import (
    COUNTER_MAX, DATE_MAX, DATE_MIN, UNIT_MAX, InputError, clean_date, clean_text,
    has_unsafe_chars, int_in_range, load_json,
)


UUID_PATTERN = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.ASCII | re.IGNORECASE)
DATE_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
TASHKENT = ZoneInfo("Asia/Tashkent")
WRITE_STEPS = ("write", "correction_write")
SKIP_STEPS = ("skip", "correction_skip")
CONFLICT_ERRORS = (
    "already_answered",
    "session_finished",
    "session_not_started",
    "session_incomplete",
    "question_out_of_order",
    "client_event_id_conflict",
)
DATABASE_ERRORS = (DatabaseError, PsycopgError)
JSON_ERRORS = (ValueError, RecursionError, RequestDataTooBig)
MISSING = object()


def _json(data, status=200):
    return JsonResponse(
        data, status=status, safe=False,
        headers={"Cache-Control": "private, no-store"},
    )


def _error(code, status):
    return _json({"error": code}, status)


def _endpoint(method, *, authenticated=True):
    def decorate(view):
        @wraps(view)
        async def wrapped(request, **kwargs):
            if request.method != method:
                response = _error("method_not_allowed", 405)
                response["Allow"] = method
                return response
            if authenticated and not (await request.auser()).is_authenticated:
                return _error("unauthorized", 401)
            return await view(request, **kwargs)
        return wrapped
    return decorate


def _database_diagnostics(exc):
    while isinstance(exc, DatabaseError) and exc.__cause__ is not None:
        exc = exc.__cause__
    return getattr(exc, "diag", None)


def _sqlstate(exc):
    return getattr(_database_diagnostics(exc), "sqlstate", None)


@_endpoint("GET")
async def me(request):
    user = await request.auser()
    try:
        roles = await query(
            request,
            "select role from public.user_roles where user_id = %s::uuid",
            [str(user.pk)],
        )
    except (Http404, StateConflict, *DATABASE_ERRORS):
        return _error("lookup_failed", 500)
    return _json({
        "id": str(user.pk),
        "display_name": user.display_name,
        "roles": [row["role"] for row in roles],
    })


@_endpoint("GET")
async def today(request):
    try:
        data = await rpc(request, "my_daily_work")
    except RateLimited as exc:
        return _rate_limited(exc)
    except Http404:
        return _error("daily_work_unavailable", 403)
    except (StateConflict, *DATABASE_ERRORS):
        return _error("daily_work_unavailable", 500)
    return _json(data)


async def _directory_lookup(request, id, sql):
    if not UUID_PATTERN.fullmatch(id):
        return _error("invalid_id", 400)
    try:
        rows = await query(request, sql, [id])
    except Http404:
        return _error("not_found", 404)
    except (StateConflict, *DATABASE_ERRORS):
        return _error("lookup_failed", 500)
    if not rows:
        return _error("not_found", 404)
    return _json(rows[0])


@_endpoint("GET")
async def group(request, id):
    return await _directory_lookup(
        request, id, "select id, name, level, starts_on from public.groups where id = %s::uuid",
    )


@_endpoint("GET")
async def profile(request, id):
    return await _directory_lookup(
        request, id, "select id, display_name from public.profiles where id = %s::uuid",
    )


def _reject_json_constant(value):
    raise ValueError(f"Invalid JSON constant: {value}")


def _request_json(request, *, allow_empty):
    return load_json(request.body, allow_empty=allow_empty)


def _integer_at_least(value, minimum):
    # Upper bound: the SQL parameters are int4, and no real session comes near 100000.
    return int_in_range(value, minimum, COUNTER_MAX)


def _has_control_chars(text):
    return has_unsafe_chars(text)


def _session_options(body):
    if not isinstance(body, dict):
        return None
    if "session_kind" in body:
        kind = body["session_kind"]
        if not isinstance(kind, str) or kind not in SESSION_KINDS:
            return None
    if "round_number" in body and not _integer_at_least(body["round_number"], 0):
        return None
    return {
        "session_kind": body.get("session_kind"),
        "round_number": int(body["round_number"]) if "round_number" in body else None,
    }


def _utf16_length(value):
    return len(value.encode("utf-16-le", errors="surrogatepass")) // 2


def _answer_options(body):
    options = _session_options(body)
    if options is None:
        return None
    event_id = body.get("client_event_id")
    if not isinstance(event_id, str):
        return None
    event_id = event_id.strip()
    question = body.get("question")
    if (
        not 1 <= _utf16_length(event_id) <= 120
        or _has_control_chars(event_id)
        or not _integer_at_least(question, 1)
    ):
        return None

    step = body.get("step", MISSING)
    skip = body.get("skip", MISSING)
    if step is not MISSING and step not in WRITE_STEPS + SKIP_STEPS:
        return None
    if skip is not MISSING and type(skip) is not bool:
        return None
    if (skip is True and step in WRITE_STEPS) or (skip is False and step in SKIP_STEPS):
        return None

    is_skip = skip is True or step in SKIP_STEPS
    answer = body.get("answer", "" if is_skip else None)
    if not isinstance(answer, str) or _utf16_length(answer) > 250 or _has_control_chars(answer):
        return None
    return {
        **options,
        "client_event_id": event_id,
        "question": int(question),
        "step": None if step is MISSING else step,
        "written": "" if is_skip else answer,
    }


async def _session_rpc(request, function, id, params, *, failure, conflict):
    try:
        data = await rpc(request, function, target=(id.lower(), "uuid"), **params)
    except RateLimited as exc:
        return _rate_limited(exc)
    except Http404:
        return _error("forbidden", 403)
    except StateConflict:
        return _error(failure, 500)
    except DATABASE_ERRORS as exc:
        diagnostics = _database_diagnostics(exc)
        code = getattr(diagnostics, "sqlstate", None)
        if code == "22023" or isinstance(exc, InvalidInput):
            return _error("invalid_payload", 400)
        if code == "P0409":
            message = getattr(diagnostics, "message_primary", None)
            return _error(message if message in CONFLICT_ERRORS else conflict, 409)
        return _error(failure, 500)
    if data is None or data is False:
        return _error(failure, 500)
    return _json(data)


@_endpoint("POST")
async def answers(request, id):
    if not UUID_PATTERN.fullmatch(id):
        return _error("invalid_id", 400)
    try:
        body = _request_json(request, allow_empty=False)
    except JSON_ERRORS:
        return _error("invalid_json", 400)
    params = _answer_options(body)
    if params is None:
        return _error("invalid_payload", 400)
    return await _session_rpc(
        request, "submit_session_answer", id, params,
        failure="answer_recording_failed", conflict="already_answered",
    )


@_endpoint("POST")
async def finish(request, id):
    if not UUID_PATTERN.fullmatch(id):
        return _error("invalid_id", 400)
    try:
        body = _request_json(request, allow_empty=True)
    except JSON_ERRORS:
        return _error("invalid_json", 400)
    params = _session_options(body)
    if params is None:
        return _error("invalid_payload", 400)
    return await _session_rpc(
        request, "finish_session", id, params,
        failure="session_finish_failed", conflict="session_incomplete",
    )


def _date(value):
    return clean_date(value, min=DATE_MIN, max=DATE_MAX)


@_endpoint("GET")
async def teacher_report(request, id):
    # URLSearchParams.get returns the first occurrence of a parameter.
    filters = {key: values[0] for key, values in request.GET.lists()}
    learner = filters.get("learner") or None
    status = filters.get("status") or None
    if (
        not UUID_PATTERN.fullmatch(id)
        or (learner and not UUID_PATTERN.fullmatch(learner))
        or status not in (None, "open", "overdue", "completed")
    ):
        return _error("invalid_filters", 400)

    try:
        to_day = _date(filters["to"]) if filters.get("to") else datetime.now(TASHKENT).date()
        from_day = _date(filters["from"]) if filters.get("from") else to_day - timedelta(days=29)
    except (ValueError, OverflowError):
        return _error("invalid_filters", 400)
    if from_day > to_day:
        return _error("invalid_filters", 400)
    unit = filters.get("unit") or None
    if unit is not None:
        try:
            unit = clean_text(unit, max_len=UNIT_MAX)
        except InputError:
            return _error("invalid_filters", 400)

    try:
        data = await rpc(
            request, "teacher_group_report",
            target=(id, "uuid"),
            from_day=(from_day.isoformat(), "date"),
            to_day=(to_day.isoformat(), "date"),
            learner=(learner, "uuid"),
            unit_name=unit,
            assignment_status=status,
        )
    except Http404:
        return _error("not_found", 404)
    except DATABASE_ERRORS as exc:
        if isinstance(exc, InvalidInput) or _sqlstate(exc) in ("22007", "22008", "22023"):
            return _error("invalid_filters", 400)
        return _error("report_unavailable", 500)
    except (RateLimited, StateConflict):
        return _error("report_unavailable", 500)
    return _json(data)


@_endpoint("GET", authenticated=False)
async def openapi(request):
    try:
        data = await sync_to_async(Path(settings.OPENAPI_PATH).read_text)(encoding="utf-8")
        document = json.loads(data, parse_constant=_reject_json_constant)
    except (OSError, ValueError, RecursionError):
        return _error("openapi_unavailable", 500)
    return _json(document)
