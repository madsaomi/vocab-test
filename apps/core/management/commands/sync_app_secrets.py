from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection


class Command(BaseCommand):
    """Copy PRONUNCIATION_SIGNING_SECRET into private.app_secrets.

    record_pronunciation_attempt verifies HMAC signatures in SQL against that row, so the database
    and Django must share one secret. Next.js relied on database/seeds/seed.sql for it; Django sets it from
    the environment at start-up. Prints no secret value.
    """

    help = "Store the pronunciation signing secret where SQL verifies signatures."

    def handle(self, *args, **options):
        secret = settings.PRONUNCIATION_SIGNING_SECRET or ""
        if not secret:
            self.stdout.write("app secrets: PRONUNCIATION_SIGNING_SECRET not set, skipped")
            return
        if len(secret) < 32:
            raise CommandError("PRONUNCIATION_SIGNING_SECRET must be at least 32 characters")
        with connection.cursor() as cursor:
            cursor.execute(
                "insert into private.app_secrets (name, value) values ('pronunciation_signing_secret', %s) "
                "on conflict (name) do update set value = excluded.value",
                [secret],
            )
        self.stdout.write("app secrets: pronunciation signing secret stored")
