"""Daily Telegram digest: replaces the Vercel cron that called /api/internal/telegram-digest.

Runs at 10:00 Asia/Tashkent via a scheduler. Mirrors
src/app/api/internal/telegram-digest/route.ts minus the HTTP secret/auth check.
"""
from django.core.management.base import BaseCommand, CommandError

from apps.notifications import digest as notifications


class Command(BaseCommand):
    help = "Claim and deliver due Telegram notifications (the daily 10:00 parent digest)."

    def handle(self, *args, **options):
        try:
            result = notifications.run_telegram_digest()
        except notifications.DigestError as exc:
            raise CommandError(str(exc)) from exc

        if result is None:
            self.stdout.write("telegram digest: notifications disabled (dry run), nothing sent")
            return

        processed, stale, failed = result
        self.stdout.write(
            f"telegram digest: processed={processed}, stale={stale}, failed={failed}"
        )
        if failed:
            raise CommandError(f"telegram digest: {failed} delivery result(s) not recorded")
