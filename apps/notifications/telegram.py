"""Telegram webhook and the internal daily-digest endpoint.

Django ports of src/app/api/telegram/webhook/route.ts and
src/app/api/internal/telegram-digest/route.ts. The webhook is csrf_exempt: Telegram has no
Django session, so it authenticates with the X-Telegram-Bot-Api-Secret-Token header instead.
"""
import hmac
import json
import re

from asgiref.sync import sync_to_async
from django.conf import settings
from django.db import DatabaseError
from django.http import Http404, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt

from apps.notifications import digest as notifications
from apps.core.db import RateLimited, StateConflict, service_rpc_sync
from apps.core.validation import InputError, load_json

# A Telegram text message is at most 4096 characters, so a real update stays far below this.
MAX_BODY_BYTES = 64 * 1024
MAX_SAFE_INTEGER = 2**53 - 1

# create_guardian_link_code issues exactly 12 hex characters.
START_WITH_CODE = re.compile(r"^/start(?:@\w+)?\s+([0-9A-F]{12})$", re.IGNORECASE | re.ASCII)
START_ALONE = re.compile(r"^/start(?:@\w+)?$", re.IGNORECASE | re.ASCII)
START_WITH_ARGUMENT = re.compile(r"^/start(?:@\w+)?\s+\S", re.IGNORECASE | re.ASCII)

HELP_TEXT = (
    "Здравствуйте! Это бот Stanford Vocabulary: он присылает родителям новости об учёбе ребёнка.\n"
    "Чтобы подключиться, отправьте /start и код от менеджера, например: /start КОД"
)
BAD_CODE_TEXT = (
    "Не удалось распознать код. В нём 12 символов: цифры и буквы A–F, без пробелов.\n"
    "Проверьте его и отправьте ещё раз: /start КОД. Если не получится, попросите менеджера выдать новый."
)
EXPIRED_CODE_TEXT = (
    "Этот код не подошёл или уже не действует.\n"
    "Попросите у менеджера Stanford новый код и отправьте его так: /start КОД"
)
LINKED_TEXT = (
    "Готово! Теперь сюда будут приходить сообщения о заданиях Stanford Vocabulary.\n"
    "Больше ничего делать не нужно."
)


def _pg_error(exc):
    return exc.__cause__ or exc


def _reply(chat_id, text):
    # Telegram accepts one Bot API call in the webhook response, so no bot token is needed here.
    return JsonResponse({"method": "sendMessage", "chat_id": chat_id, "text": text})


@csrf_exempt
async def webhook(request):
    if request.method != "POST":
        return JsonResponse({"error": "method_not_allowed"}, status=405)

    expected = settings.TELEGRAM_WEBHOOK_SECRET
    if not expected:
        return JsonResponse({"error": "webhook_not_configured"}, status=503)

    provided = request.headers.get("x-telegram-bot-api-secret-token", "")
    if not _secret_matches(provided, expected):
        return JsonResponse({"error": "unauthorized"}, status=401)

    # Reject by the declared size before Django reads the body into memory.
    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        declared = 0
    if declared > MAX_BODY_BYTES:
        return JsonResponse({"error": "payload_too_large"}, status=413)

    body = request.body
    if len(body) > MAX_BODY_BYTES:
        return JsonResponse({"error": "payload_too_large"}, status=413)

    try:
        # Real updates nest a few levels (reply_to_message, entities); 20 is generous.
        update = load_json(body, max_bytes=MAX_BODY_BYTES, max_depth=20)
    except InputError:
        return JsonResponse({"error": "invalid_json"}, status=400)

    if not isinstance(update, dict):
        return JsonResponse({"ok": True, "ignored": True})

    message = update.get("message")
    if not isinstance(message, dict):
        return JsonResponse({"ok": True, "ignored": True})

    text = message.get("text")
    chat = message.get("chat")
    chat_id = chat.get("id") if isinstance(chat, dict) else None
    chat_type = chat.get("type") if isinstance(chat, dict) else None

    if (
        not isinstance(text, str)
        or not isinstance(chat_id, int)
        or isinstance(chat_id, bool)
        or not (-MAX_SAFE_INTEGER <= chat_id <= MAX_SAFE_INTEGER)
    ):
        return JsonResponse({"ok": True, "ignored": True})

    if chat_type != "private" or chat_id <= 0:
        return JsonResponse({"ok": True, "rejected": "group_chat_forbidden"})

    trimmed = text.strip()
    match = START_WITH_CODE.match(trimmed)
    if not match:
        if START_ALONE.match(trimmed):
            return _reply(chat_id, HELP_TEXT)
        # A code with the wrong shape (Cyrillic look-alike letters, a hyphen, extra words)
        # gets an answer too.
        if START_WITH_ARGUMENT.match(trimmed):
            return _reply(chat_id, BAD_CODE_TEXT)
        return JsonResponse({"ok": True, "ignored": True})

    try:
        await sync_to_async(service_rpc_sync)(
            "confirm_telegram_guardian_link",
            code=match.group(1).upper(),
            chat_id=chat_id,
        )
    except DatabaseError as exc:
        error = _pg_error(exc)
        if getattr(error, "diag", None) is not None and error.diag.sqlstate == "22023":
            return _reply(chat_id, EXPIRED_CODE_TEXT)
        return JsonResponse({"error": "telegram_link_failed"}, status=503)
    except (Http404, RateLimited, StateConflict):
        # Any non-invalid-code failure: report it, never disclose which code was at fault.
        return JsonResponse({"error": "telegram_link_failed"}, status=503)

    return _reply(chat_id, LINKED_TEXT)


def _secret_matches(provided: str, expected: str) -> bool:
    # Compare bytes: str compare_digest raises TypeError on non-ASCII header values (would be 500).
    return hmac.compare_digest(provided.encode("utf-8", "surrogateescape"), expected.encode("utf-8"))


@never_cache
def internal_digest(request):
    if request.method != "GET":
        return JsonResponse({"error": "method_not_allowed"}, status=405)

    secret = settings.CRON_SECRET
    if not secret:
        return JsonResponse({"error": "digest_job_not_configured"}, status=503)

    expected = f"Bearer {secret}"
    provided = request.headers.get("authorization", "")
    if not _secret_matches(provided, expected):
        return JsonResponse({"error": "unauthorized"}, status=401)

    try:
        result = notifications.run_telegram_digest()
    except notifications.DigestError as exc:
        return JsonResponse({"error": str(exc)}, status=503)

    if result is None:
        return JsonResponse({"processed": 0, "dry_run": True})
    processed, stale, failed = result
    if failed > 0:
        return JsonResponse(
            {"error": "digest_record_failed", "processed": processed, "stale": stale},
            status=503,
        )
    return JsonResponse({"processed": processed, "stale": stale})
