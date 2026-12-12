"""Telegram notification delivery (src/server/notifications.ts) and the daily digest
orchestration from src/app/api/internal/telegram-digest/route.ts.

The business rules (building the per-parent report, deduplication, claim/retry state) live
in the unchanged public.* SQL functions; this module only sends messages and records results.
"""
import json
import urllib.error
import urllib.request
from dataclasses import dataclass

from django.conf import settings

from apps.core.db import StateConflict, service_query_sync, service_rpc_sync

SENT = "sent"
FAILED_RETRYABLE = "failed_retryable"
FAILED_PERMANENT = "failed_permanent"
DRY_RUN = "dry_run"

TELEGRAM_SEND_URL = "https://api.telegram.org/bot{token}/sendMessage"
TIMEOUT_SECONDS = 8
# Number.isSafeInteger in the reference: a Telegram chat id must fit in a double.
MAX_SAFE_INTEGER = 2**53 - 1


class DigestError(Exception):
    """A digest run cannot proceed (missing configuration or a failed claim)."""


@dataclass
class DeliveryResult:
    status: str
    provider_response: str | None = None
    error_message: str | None = None


def send_telegram_notification(chat_id, text) -> DeliveryResult:
    """Send one message through the Telegram Bot API, mirroring sendTelegramNotification."""
    if (
        not isinstance(chat_id, int)
        or isinstance(chat_id, bool)
        or not (-MAX_SAFE_INTEGER <= chat_id <= MAX_SAFE_INTEGER)
        or chat_id <= 0
    ):
        return DeliveryResult(FAILED_PERMANENT, None, "group_chat_forbidden")

    enabled = settings.TELEGRAM_NOTIFICATIONS_ENABLED == "true"
    token = settings.TELEGRAM_BOT_TOKEN
    if not enabled or not token:
        return DeliveryResult(DRY_RUN, "dry_run", None)

    request = urllib.request.Request(
        TELEGRAM_SEND_URL.format(token=token),
        data=json.dumps({
            "chat_id": chat_id,
            "text": text,
            "disable_web_page_preview": True,
        }).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            status = response.status
    except urllib.error.HTTPError as exc:
        status = exc.code
    except Exception:
        # Like the Next.js catch {}: any other failure (BadStatusLine, ssl, ...) means the outcome
        # is unknown; never let one parent's send abort the run for everyone else.
        return DeliveryResult(FAILED_PERMANENT, None, "delivery_outcome_unknown")

    if 200 <= status < 300:
        return DeliveryResult(SENT, None, None)
    if status == 429:
        return DeliveryResult(FAILED_RETRYABLE, None, f"http_{status}")
    return DeliveryResult(
        FAILED_PERMANENT,
        None,
        "delivery_outcome_unknown" if status >= 500 else f"http_{status}",
    )


MAX_CLAIM_BATCHES = 50


def run_telegram_digest():
    """Claim due notifications and deliver them, one by one.

    Returns ``(processed, stale, failed)``, or ``None`` when notifications are disabled
    (a dry run: nothing is claimed, exactly like the Next.js route). Raises
    :class:`DigestError` when the bot token is missing or the claim fails.
    """
    if settings.TELEGRAM_NOTIFICATIONS_ENABLED != "true":
        return None
    if not settings.TELEGRAM_BOT_TOKEN:
        raise DigestError("digest_delivery_not_configured")

    processed = 0
    stale = 0
    failed = 0
    # claim_due_telegram_notifications hands out at most 20 rows per call; keep claiming until the
    # queue is empty so every parent gets the 10:00 digest in one run (Next.js claimed once).
    for _batch in range(MAX_CLAIM_BATCHES):
        try:
            notifications = service_query_sync(
                "select * from public.claim_due_telegram_notifications()"
            )
        except Exception as exc:
            if processed or stale or failed:
                break
            raise DigestError("digest_claim_failed") from exc
        if not notifications:
            break
        for notification in notifications:
            result = send_telegram_notification(
                notification["chat_id"], notification["message_text"],
            )
            try:
                service_rpc_sync(
                    "record_notification_delivery",
                    target_notification=(notification["notification_id"], "uuid"),
                    delivery_status=result.status,
                    provider_response=result.provider_response,
                    error_message=result.error_message,
                )
            except StateConflict:
                # 55000: the claim expired and the row was already marked delivery_outcome_unknown.
                stale += 1
            except Exception:
                failed += 1
            else:
                processed += 1
    return processed, stale, failed
