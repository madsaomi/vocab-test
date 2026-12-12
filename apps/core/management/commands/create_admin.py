import os
import uuid
from getpass import getpass

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.db import connection, transaction

from apps.accounts.models import Account
from apps.core.validation import InputError, clean_text


class Command(BaseCommand):
    """Create the first administrator (or reset an existing one) as the database owner.

    The password comes from CREATE_ADMIN_PASSWORD or an interactive prompt. Neither the password
    nor its hash is ever printed. Running again with the same email does not duplicate anything:
    it re-activates the profile, ensures the admin role and sets the new password.
    """

    help = "Create an administrator: auth.users row, profile, admin role and Django account."

    def add_arguments(self, parser):
        parser.add_argument("email")
        parser.add_argument("name", help="Display name")

    def handle(self, *args, **options):
        email = options["email"].strip().lower()
        if not options["name"].strip():
            raise CommandError("Name must not be empty.")
        try:
            name = clean_text(options["name"], max_len=120, label="Name")
        except InputError as exc:
            raise CommandError(f"Invalid name: {exc}") from None
        if len(email) > 150 or email.endswith("@students.invalid"):
            raise CommandError("Invalid email address.")
        try:
            validate_email(email)
        except ValidationError:
            raise CommandError("Invalid email address.") from None
        if not name:
            raise CommandError("Name must not be empty.")

        password = os.environ.get("CREATE_ADMIN_PASSWORD") or self._prompt()
        probe = Account(username=email, email=email, display_name=name)
        try:
            validate_password(password, probe)
        except ValidationError as exc:
            raise CommandError("Password rejected: " + " ".join(exc.messages)) from None

        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("select pg_advisory_xact_lock(1801290425)")
            account = Account.objects.select_for_update().filter(username=email).first()
            user_id = account.pk if account else None
            if user_id is None:
                cursor.execute(
                    "select id from auth.users where lower(email) = %s and deleted_at is null", [email]
                )
                row = cursor.fetchone()
                user_id = row[0] if row else uuid.uuid4()
            cursor.execute(
                "insert into auth.users (id, email, email_confirmed_at) values (%s, %s, now()) "
                "on conflict (id) do nothing",
                [user_id, email],
            )
            cursor.execute(
                "insert into public.profiles (id, display_name, active) values (%s, %s, true) "
                "on conflict (id) do update set display_name = excluded.display_name, active = true",
                [user_id, name],
            )
            cursor.execute(
                "insert into public.user_roles (user_id, role) values (%s, 'admin') on conflict do nothing",
                [user_id],
            )
            created = account is None
            if created:
                account = Account(id=user_id, username=email)
            account.email = email
            account.display_name = name
            account.is_active = True
            account.set_password(password)
            account.save(force_insert=created)

        self.stdout.write(f"administrator {'created' if created else 'updated'}: {email}")

    def _prompt(self):
        password = getpass("Administrator password: ")
        if password != getpass("Repeat password: "):
            raise CommandError("Passwords do not match.")
        return password
