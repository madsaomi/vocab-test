"""Focus telemetry API: POST /api/sessions/events.

Mirrors src/app/api/sessions/events/route.ts. The client sends its X-CSRFToken
header and the CSRF cookie; Django's CsrfViewMiddleware enforces CSRF and is
intentionally not disabled.
"""
import json
import re
from datetime import datetime, timezone

from django.http import Http404, HttpResponse, JsonResponse

from .legacy import RateLimited, rpc

RATE_LIMITED_MESSAGE = "Слишком много запросов подряд. Подождите немного и попробуйте снова."

SESSION_KINDS = frozenset({"check", "followup", "review"})
PHASES = frozenset({"question", "pronunciation", "correction_question", "feedback"})
SIGNALS = frozenset({"visibility_hidden", "window_blur", "pagehide", "paste_attempt", "active_tick"})
_UUID_RE = re.compile(r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$", re.IGNORECASE)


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
    return parsed


def _is_int(value):
    # JSON booleans are Python bool, a subclass of int; the reference route rejects them.
    return isinstance(value, int) and not isinstance(value, bool)


async def focus_events(request):
    if request.method != "POST":
        return JsonResponse({"error": "method_not_allowed"}, status=405)

    user = await request.auser()
    if not user.is_authenticated:
        return JsonResponse({"error": "unauthorized"}, status=401)

    try:
        body = json.loads(request.body or b"")
    except (json.JSONDecodeError, UnicodeDecodeError):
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

    valid = (
        isinstance(session_kind, str) and session_kind in SESSION_KINDS
        and isinstance(session_id, str) and _UUID_RE.fullmatch(session_id)
        and _is_int(round_number) and round_number >= 0
        and _is_int(question) and question >= 0
        and isinstance(phase, str) and phase in PHASES
        and isinstance(signal, str) and signal in SIGNALS
        and started is not None and ended is not None and ended >= started
        and _is_int(duration_ms) and 0 <= duration_ms <= 86400000
        and 1 <= len(event_id) <= 120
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
        retry_after = min(exc.retry_after, 86400) if exc.retry_after > 0 else 60
        return JsonResponse(
            {"error": "rate_limited", "message": RATE_LIMITED_MESSAGE},
            status=429,
            headers={"Retry-After": str(retry_after), "Cache-Control": "private, no-store"},
        )
    except Http404:
        # rpc() turns SQLSTATE 42501 (not the caller's session, not a student) into
        # Http404; the reference route answers 403 in this case.
        return JsonResponse({"error": "forbidden"}, status=403)

    return HttpResponse(status=204)
