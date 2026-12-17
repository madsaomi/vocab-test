"""Server-side pronunciation assessment and the SQL signing contract."""
import hashlib
import hmac
import json
import math
import re
import time
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from asgiref.sync import sync_to_async
from django.conf import settings
from django.http import Http404

from apps.core.db import RateLimited, rpc
from apps.pronunciation.homophones import sounds_like

ENDPOINT = "/api/sessions/pronunciation"
MAX_AUDIO_BYTES = 2 * 1024 * 1024
MAX_REQUEST_BYTES = MAX_AUDIO_BYTES + 64 * 1024
MAX_WAV_BYTES = 44 + 16_000 * 2 * 10
MAX_PROVIDER_RESPONSE_BYTES = 128 * 1024
# The database keeps the question open for another try on these reasons (migrations 0017 and 0018).
LOW_CONFIDENCE = "low_confidence"
NO_SPEECH = "no_speech"


@dataclass(frozen=True)
class Outcome:
    status: str
    confidence: float | None
    reason: str | None
    provider: str
    model_version: str


def issued_at_ms():
    return time.time_ns() // 1_000_000


def canonical_word_request(learner_id, session_kind, session_id, round_number, question, issued_at):
    return "\n".join((
        "pronunciation-word-v1",
        str(learner_id).lower(),
        session_kind,
        str(session_id).lower(),
        str(round_number),
        str(question),
        "expected_word",
        str(issued_at),
    ))


def canonical_attempt(learner_id, session_kind, session_id, round_number, question,
                      attempt_number, outcome, issued_at):
    return "\n".join((
        "pronunciation-attempt-v1",
        str(learner_id).lower(),
        session_kind,
        str(session_id).lower(),
        str(round_number),
        str(question),
        str(attempt_number),
        outcome.status,
        "" if outcome.confidence is None else f"{outcome.confidence:.3f}",
        outcome.provider.encode().hex(),
        outcome.model_version.encode().hex(),
        (outcome.reason or "").encode().hex(),
        str(issued_at),
    ))


def sign(payload):
    secret = settings.PRONUNCIATION_SIGNING_SECRET
    if len(secret) < 32:
        return None
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()


def mock_enabled():
    return settings.DEBUG and settings.PRONUNCIATION_PROVIDER == "mock"


def vosk_endpoint():
    if settings.PRONUNCIATION_PROVIDER != "vosk" or len(settings.VOSK_SERVICE_TOKEN) < 32:
        return None
    try:
        url = urlsplit(settings.VOSK_SERVICE_URL.strip())
        if url.scheme not in {"http", "https"} or not url.hostname or url.username is not None:
            return None
        _ = url.port
    except ValueError:
        return None
    return urlunsplit((url.scheme, url.netloc, "/v1/recognize", "", ""))


def provider_configured():
    return mock_enabled() or vosk_endpoint() is not None


def expected_words(entry):
    normalized = re.sub(r"\([^)]*\)", " ", entry.lower())
    return re.findall(r"[a-z']+", normalized.replace("’", "'").replace("-", " "))


def min_confidence():
    try:
        value = float(settings.PRONUNCIATION_MIN_CONFIDENCE)
    except (TypeError, ValueError):
        return 0.6
    return value if 0 < value <= 1 else 0.6


def unavailable(reason, provider="vosk", model_version="unknown"):
    return Outcome("unavailable", None, reason, provider, model_version)


def contains(words, expected):
    return any(
        all(sounds_like(word, target) for word, target in zip(words[start:], expected))
        for start in range(len(words) - len(expected) + 1)
    )


def decide_pronunciation(expected, missing, alternatives, model_version):
    if not expected:
        return unavailable("invalid_word", model_version=model_version)
    if any(isinstance(word, str) for word in missing):
        return unavailable("word_not_in_model", model_version=model_version)

    heard = []
    for item in alternatives:
        if not isinstance(item, dict) or not isinstance(item.get("words"), list):
            continue
        confidence = item.get("conf")
        if type(confidence) not in (int, float) or not 0 <= confidence <= 1:
            continue
        heard.append(([word.lower() for word in item["words"] if isinstance(word, str)], confidence))

    likeliest = max(heard, key=lambda item: item[1], default=([], 0))[0]
    # Vosk hears plain microphone noise as the word "the".
    if set(likeliest) <= {"the"} and not contains(likeliest, expected):
        return unavailable(NO_SPEECH, model_version=model_version)

    # The recognizer splits its certainty between spellings of one sound (two/to/too), so add them up.
    score = min(1, sum(confidence for words, confidence in heard if contains(words, expected)))
    confidence = math.floor(score * 1000 + 0.5) / 1000
    if score >= min_confidence():
        return Outcome("correct", confidence, None, "vosk", model_version)
    if not contains(likeliest, expected):
        return Outcome("issue", None, "different_word", "vosk", model_version)
    # SPEC section 6: an unsure recognizer is no reliable assessment, so it is never the student's mistake.
    return Outcome("unavailable", confidence, LOW_CONFIDENCE, "vosk", model_version)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def evaluate_vosk(endpoint, entry, audio, mime_type):
    if mime_type == "audio/wav" and len(audio) == 44:
        return unavailable(NO_SPEECH, model_version="precheck")
    if mime_type != "audio/wav" or not 44 <= len(audio) <= MAX_WAV_BYTES:
        return unavailable("unsupported_audio")

    words = expected_words(entry)
    header_word = " ".join(words)
    if not header_word or len(header_word) > 120:
        return unavailable("invalid_word")

    try:
        request = Request(endpoint, data=audio, method="POST", headers={
            "Authorization": f"Bearer {settings.VOSK_SERVICE_TOKEN}",
            "Content-Type": "audio/wav",
            "X-Expected-Word": header_word,
        })
        with build_opener(NoRedirect()).open(request, timeout=8) as response:
            raw = response.read(MAX_PROVIDER_RESPONSE_BYTES + 1)
    except HTTPError as exc:
        exc.close()
        return unavailable("unsupported_audio" if exc.code in {413, 415} else "provider_error")
    except (URLError, OSError, ValueError):
        return unavailable("provider_error")

    if len(raw) > MAX_PROVIDER_RESPONSE_BYTES:
        return unavailable("invalid_provider_result")
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError):
        return unavailable("invalid_provider_result")
    if not isinstance(body, dict):
        return unavailable("invalid_provider_result")
    reported = body.get("model_version")
    model_version = (reported.strip()[:80] if isinstance(reported, str) else "") or "unknown"
    try:
        model_version.encode()
    except UnicodeEncodeError:
        return unavailable("invalid_provider_result")
    if "\0" in model_version:
        return unavailable("invalid_provider_result")
    missing = body.get("missing_from_model")
    alternatives = body.get("alternatives")
    if not isinstance(missing, list) or not isinstance(alternatives, list):
        return unavailable("invalid_provider_result", model_version=model_version)
    return decide_pronunciation(words, missing, alternatives, model_version)


async def evaluate(entry, audio, mime_type, hint=None):
    if mock_enabled():
        if not audio:
            return unavailable("empty_audio", "mock", "mock-v1")
        if hint == "issue":
            return Outcome("issue", 0.45, "pronunciation_issue", "mock", "mock-v1")
        return Outcome("correct", 0.92, None, "mock", "mock-v1")

    endpoint = vosk_endpoint()
    if endpoint is None:
        return unavailable("provider_not_configured", "unconfigured", "none")
    return await sync_to_async(evaluate_vosk, thread_sensitive=False)(
        endpoint, entry, audio, mime_type,
    )


async def step_context(request, state, session_kind, session_id, round_number=0):
    """Return the template payload and whether restore was rate limited."""
    if not isinstance(state, dict) or state.get("phase") != "pronunciation":
        return None, False

    fields = {
        "session_kind": session_kind,
        "session_id": str(session_id),
        "round_number": round_number,
        "question": state["question"],
    }
    rate_limited = False
    restored = None
    try:
        restored = await rpc(request, "pronunciation_question_context", **{
            **fields, "session_id": (fields["session_id"], "uuid"),
        })
    except RateLimited:
        rate_limited = True
    except Http404:
        # The question may have been finalized in another tab since the page read.
        pass

    restore = None
    if isinstance(restored, dict):
        attempts = restored["attempts_used"]
        audio = restored.get("audio")
        restore = {
            "attempts_used": attempts,
            "max_attempts": restored["max_attempts"],
            "issue_recorded": restored["issue_recorded"],
            "audio": audio if attempts > 0 and isinstance(audio, str)
            and audio.startswith("https://") else None,
        }
    return {
        "endpoint": ENDPOINT,
        "fields": fields,
        "use_wav": vosk_endpoint() is not None,
        "restore": restore,
        "prompt": state.get("prompt", ""),
        "context": state.get("context"),
    }, rate_limited
