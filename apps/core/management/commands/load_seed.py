"""Load the synthetic fixtures from database/seeds/seed.sql and create matching Django accounts.

Supabase holds no real data (owner decision, 10 Dec 2026), so the pilot database is filled
with the same public test set the Next.js app uses locally. Output is counts only.
"""
import os
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from apps.accounts.models import Account

SEED_MARKER = "00000000-0000-4000-8000-000000000001"
DEMO_VOCABULARY = Path(__file__).resolve().parents[4] / "database" / "seeds" / "demo_vocabulary.sql"


class Command(BaseCommand):
    help = "Load database/seeds/seed.sql into the pilot database once and sync Django accounts."

    def add_arguments(self, parser):
        parser.add_argument("--demo", action="store_true",
                            help="Also load demo vocabulary (Beginner, days 1-6) and issue assignments through today.")

    @transaction.atomic
    def handle(self, *args, **options):
        path = Path(os.environ.get("LEGACY_SEED_FILE", "/legacy/seed.sql"))
        if not path.is_file():
            raise CommandError(f"Seed file not found: {path}")
        with connection.cursor() as cursor:
            cursor.execute("select pg_advisory_xact_lock(1801290424)")
            cursor.execute("select exists (select 1 from auth.users where id = %s)", [SEED_MARKER])
            loaded = cursor.fetchone()[0]
            if not loaded:
                cursor.execute(path.read_text(encoding="utf-8-sig"))
            demo = ""
            if options["demo"]:
                cursor.execute("select exists (select 1 from public.word_senses where word_key like 'demo-%%')")
                if not cursor.fetchone()[0]:
                    cursor.execute(DEMO_VOCABULARY.read_text(encoding="utf-8"))
                # pg_cron did this hourly in Supabase; a scheduled command replaces it in stage 6.
                cursor.execute("select private.issue_assignments(null, (now() at time zone 'Asia/Tashkent')::date)")
                cursor.execute("select count(*) from public.assignments")
                demo = f"; assignments: {cursor.fetchone()[0]}"
            cursor.execute("""
                select u.id, lower(u.email), p.display_name, u.encrypted_password
                from auth.users u join public.profiles p on p.id = u.id
                where u.deleted_at is null and u.email is not null
            """)
            rows = cursor.fetchall()

        created = 0
        for user_id, email, display_name, password in rows:
            if Account.objects.filter(pk=user_id).exists():
                continue
            account = Account(id=user_id, username=email, email=email, display_name=display_name)
            if password and password.startswith(("$2a$", "$2b$", "$2y$")):
                account.password = "bcrypt$" + password
            else:
                account.set_unusable_password()
            account.save(force_insert=True)
            created += 1
        self.stdout.write(f"seed: {'already loaded' if loaded else 'loaded'}; accounts created: {created}, total: {len(rows)}{demo}")
