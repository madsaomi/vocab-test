"""Session APIs. CsrfViewMiddleware protects both POST endpoints."""
import json
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from django.core.exceptions import SuspiciousOperation
from django.core.files.uploadhandler import MemoryFileUploadHandler
from django.db import DatabaseError
from django.http import Http404, HttpResponse, JsonResponse
from django.http.multipartparser import MultiPartParserError

from apps.pronunciation import service as pronunciation
from apps.core.db import InvalidInput, RateLimited, StateConflict, rpc
from apps.core.validation import (
    COUNTER_MAX, EVENT_ID_MAX, INT32_MAX, InputError, has_unsafe_chars, int_in_range, load_json,
)

RATE_LIMITED_MESSAGE = "Слишком много запросов подряд. Подождите немного и попробуйте снова."

SESSION_KINDS = frozenset({"check", "followup", "review"})
PHASES = frozenset({"question", "pronunciation", "correction_question", "feedback"})
SIGNALS = frozenset({"visibility_hidden", "window_blur", "pagehide", "paste_attempt", "active_tick"})
_UUID_RE = re.compile(r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$", re.IGNORECASE)
_FORM_INT_RE = re.compile(r"[0-9]{1,10}")
FOCUS_MIN_TIME = datetime(2020, 1, 1, tzinfo=timezone.utc)
FOCUS_MAX_SPAN_SECONDS = 86400
FOCUS_UNAVAILABLE_REASON_MAX = 80
MOCK_HINT_MAX = 80


def _parse_timestamp(value):
    """Parse an ISO-8601 timestamp the same way Date.parse does in the reference route."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    try:
        offset = parsed.utcoffset()
        # PostgreSQL rejects offsets beyond +-15:59; real zones stay within +-14:00.
        if offset is None or abs(offset) > timedelta(hours=14):
            return None
        parsed.astimezone(timezone.utc)
    except (OverflowError, ValueError):
        return None
    return parsed


def _has_control_chars(text):
    return has_unsafe_chars(text)


def _is_int(value):
    # JSON booleans are Python bool, a subclass of int; the reference route rejects them.
    return isinstance(value, int) and not isinstance(value, bool)


def _rate_limited(exc):
    retry_after = min(exc.retry_after, 86400) if exc.retry_after > 0 else 60
    return JsonResponse(
        {"error": "rate_limited", "message": RATE_LIMITED_MESSAGE},
        status=429,
        headers={"Retry-After": str(retry_after), "Cache-Control": "private, no-store"},
    )


async def focus_events(request):
    if request.method != "POST":
        return JsonResponse({"error": "method_not_allowed"}, status=405)

    user = await request.auser()
    if not user.is_authenticated:
        return JsonResponse({"error": "unauthorized"}, status=401)

    try:
        body = load_json(request.body)
    except InputError:
        return JsonResponse({"error": "invalid_json"}, status=400)

    if not isinstance(body, dict):
        return JsonResponse({"error": "invalid_payload"}, status=400)

    session_kind = body.get("session_kind")
    session_id = body.get("session_id")
    round_number = body.get("round_number")
    question = body.get("question")
    phase = body.get("phase")
    signal = body.get("signal")
    started_at = body.get("started_at")
    ended_at = body.get("ended_at")
    duration_ms = body.get("duration_ms")
    client_event_id = body.get("client_event_id")

    started = _parse_timestamp(started_at)
    ended = _parse_timestamp(ended_at)
    event_id = client_event_id.strip() if isinstance(client_event_id, str) else ""
    now = datetime.now(timezone.utc)

    valid = (
        isinstance(session_kind, str) and session_kind in SESSION_KINDS
        and isinstance(session_id, str) and _UUID_RE.fullmatch(session_id)
        and _is_int(round_number) and 0 <= round_number <= COUNTER_MAX
        and _is_int(question) and 0 <= question <= COUNTER_MAX
        and isinstance(phase, str) and phase in PHASES
        and isinstance(signal, str) and signal in SIGNALS
        and started is not None and ended is not None and ended >= started
        and started >= FOCUS_MIN_TIME and ended <= now + timedelta(days=1)
        and (ended - started).total_seconds() <= FOCUS_MAX_SPAN_SECONDS
        and _is_int(duration_ms) and 0 <= duration_ms <= 86400000
        and 1 <= len(event_id) <= EVENT_ID_MAX
        and not _has_control_chars(event_id)
    )
    if not valid:
        return JsonResponse({"error": "invalid_payload"}, status=400)

    try:
        await rpc(
            request,
            "record_focus_event",
            session_kind=session_kind,
            session_id=(session_id, "uuid"),
            round_number=round_number,
            question=question,
            phase=phase,
            signal=signal,
            started_at=started,
            ended_at=ended,
            duration_ms=duration_ms,
            client_event_id=event_id,
        )
    except RateLimited as exc:
        return _rate_limited(exc)
    except Http404:
        return JsonResponse({"error": "forbidden"}, status=403)
    except InvalidInput:
        return JsonResponse({"error": "invalid_payload"}, status=400)

    return HttpResponse(status=204)


def _pronunciation_json(body, status=200):
    return JsonResponse(body, status=status, headers={"Cache-Control": "private, no-store"})


def _pronunciation_error(error, status):
    return _pronunciation_json({"error": error}, status)


class PronunciationUploadMiddleware:
    """Bound multipart parsing before CSRF inspects the POST body."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method == "POST" and request.path_info == pronunciation.ENDPOINT:
            try:
                size = int(request.META.get("CONTENT_LENGTH") or "0")
            except ValueError:
                return _pronunciation_error("invalid_form_data", 400)
            if size < 0:
                return _pronunciation_error("invalid_form_data", 400)
            if size > pronunciation.MAX_REQUEST_BYTES:
                return _pronunciation_error("invalid_audio", 413)
            request.upload_handlers = [MemoryFileUploadHandler(request)]
            try:
                # Parse once before CSRF so malformed multipart has a JSON response.
                request.POST
            except (MultiPartParserError, SuspiciousOperation):
                return _pronunciation_error("invalid_form_data", 400)
        return self.get_response(request)


def _form_int(raw, minimum):
    # fullmatch on ASCII digits: "1abc", " 1", "+1" and "٣" are not numbers.
    if not _FORM_INT_RE.fullmatch(raw):
        return None
    value = int(raw)
    return value if minimum <= value <= INT32_MAX else None


def _pronunciation_rpc_error(exc, fallback):
    database_error = getattr(exc, "__cause__", None)
    while isinstance(database_error, DatabaseError):
        database_error = database_error.__cause__
    diag = getattr(database_error, "diag", None)
    if isinstance(exc, Http404):
        message = getattr(diag, "message_primary", "") or ""
        if message.startswith(("pronunciation_signature_", "pronunciation_word_signature_")):
            return _pronunciation_error("pronunciation_signature_rejected", 409)
        return _pronunciation_error("forbidden", 403)
    if isinstance(exc, StateConflict):
        return _pronunciation_error("pronunciation_signing_not_configured", 503)
    if getattr(diag, "sqlstate", None) == "22023" or isinstance(exc, InvalidInput):
        return _pronunciation_error("invalid_payload", 400)
    return _pronunciation_error(fallback, 500)


async def pronunciation_attempt(request):
    if request.method != "POST":
        return _pronunciation_error("method_not_allowed", 405)
    user = await request.auser()
    if not user.is_authenticated:
        return _pronunciation_error("unauthorized", 401)
    if request.content_type != "multipart/form-data":
        return _pronunciation_error("invalid_form_data", 400)

    form = request.POST
    kind = form.get("session_kind", "")
    session_id = form.get("session_id", "").lower()
    round_number = _form_int(form.get("round_number", ""), 0)
    question = _form_int(form.get("question", ""), 1)
    attempt_key = form.get("attempt_key", "").lower() or None
    if (
        kind not in SESSION_KINDS or not _UUID_RE.fullmatch(session_id)
        or round_number is None or question is None
        or (attempt_key is not None and not _UUID_RE.fullmatch(attempt_key))
    ):
        return _pronunciation_error("invalid_payload", 400)

    reason = form.get("unavailable_reason", "").strip()[:FOCUS_UNAVAILABLE_REASON_MAX]
    if _has_control_chars(reason):
        return _pronunciation_error("invalid_payload", 400)
    mock_hint = form.get("mock_hint")
    if mock_hint is not None and (len(mock_hint) > MOCK_HINT_MAX or _has_control_chars(mock_hint)):
        return _pronunciation_error("invalid_payload", 400)
    audio = request.FILES.get("audio")
    if audio is not None and audio.size > pronunciation.MAX_AUDIO_BYTES:
        return _pronunciation_error("invalid_audio", 413)

    params = {
        "session_kind": kind,
        "session_id": (session_id, "uuid"),
        "round_number": round_number,
        "question": question,
    }
    fallback = "context_lookup_failed"
    try:
        context = await rpc(request, "pronunciation_question_context", **params)
        if not isinstance(context, dict):
            return _pronunciation_error(fallback, 500)

        if reason:
            outcome = pronunciation.unavailable(reason, "client", "none")
        elif audio is None or audio.size == 0:
            return _pronunciation_error("invalid_audio", 400)
        elif not pronunciation.provider_configured():
            outcome = await pronunciation.evaluate("", b"", "")
        else:
            issued_at = pronunciation.issued_at_ms()
            signature = pronunciation.sign(pronunciation.canonical_word_request(
                user.pk, kind, session_id, round_number, question, issued_at,
            ))
            if signature is None:
                return _pronunciation_error("pronunciation_signing_not_configured", 503)
            expected = await rpc(
                request, "pronunciation_expected_word", **params,
                signature=signature, issued_at=issued_at,
            )
            if not isinstance(expected, str):
                return _pronunciation_error(fallback, 500)
            outcome = await pronunciation.evaluate(
                expected, audio.read(), audio.content_type or "audio/webm", mock_hint,
            )

        issued_at = signature = None
        if outcome.status != "unavailable":
            issued_at = pronunciation.issued_at_ms()
            signature = pronunciation.sign(pronunciation.canonical_attempt(
                user.pk, kind, session_id, round_number, question,
                context["attempts_used"] + 1, outcome, issued_at,
            ))
            if signature is None:
                return _pronunciation_error("pronunciation_signing_not_configured", 503)

        fallback = "recording_failed"
        data = await rpc(
            request, "record_pronunciation_attempt", **params,
            status=outcome.status,
            confidence=None if outcome.confidence is None else Decimal(f"{outcome.confidence:.3f}"),
            reason=outcome.reason,
            provider=outcome.provider,
            model_version=outcome.model_version,
            signature=signature,
            issued_at=issued_at,
            attempt_key=(attempt_key, "uuid"),
        )
    except RateLimited as exc:
        return _rate_limited(exc)
    except (Http404, StateConflict, DatabaseError) as exc:
        return _pronunciation_rpc_error(exc, fallback)

    if not isinstance(data, dict):
        return _pronunciation_error("recording_failed", 500)
    if outcome.status == "unavailable" and data.get("finalized") is False:
        data["unsure"] = True
    return _pronunciation_json(data)
