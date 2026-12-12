import re
import uuid
from getpass import getpass

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, connection, transaction

from apps.accounts.models import Account
from apps.core.validation import InputError, clean_text


class Command(BaseCommand):
    help = "Create a student with a short login and an interactively supplied password."

    def add_arguments(self, parser):
        parser.add_argument("login")
        parser.add_argument("name")

    def handle(self, *args, **options):
        login = options["login"].strip().lower()
        if not re.fullmatch(r"[a-z][a-z0-9-]{3,23}", login):
            raise CommandError("Login must start with a letter and contain 4–24 lowercase letters, digits or hyphens.")
        try:
            name = clean_text(options["name"], max_len=120, label="Name")
        except InputError as exc:
            raise CommandError(str(exc)) from None
        if not name:
            raise CommandError("Name must not be empty.")

        # This reserved address is an internal identifier; the student signs in with the alias.
        username = f"{login}@students.invalid"
        account = Account(
            id=uuid.uuid4(), username=username, email=username, display_name=name, student_login=login,
        )
        password = getpass("Student password: ")
        if password != getpass("Repeat password: "):
            raise CommandError("Passwords do not match.")
        try:
            validate_password(password, account)
        except ValidationError as exc:
            raise CommandError("Password rejected: " + " ".join(exc.messages)) from None
        account.set_password(password)

        try:
            with transaction.atomic(), connection.cursor() as cursor:
                if Account.objects.filter(student_login=login).exists():
                    raise CommandError("This student login is already in use.")
                cursor.execute(
                    "insert into auth.users (id, email, email_confirmed_at) values (%s, %s, now())",
                    [account.pk, username],
                )
                cursor.execute(
                    "insert into public.profiles (id, display_name) values (%s, %s)",
                    [account.pk, name],
                )
                cursor.execute(
                    "insert into public.user_roles (user_id, role) values (%s, 'student')",
                    [account.pk],
                )
                account.save(force_insert=True)
        except IntegrityError:
            raise CommandError("This student login is already in use.") from None

        self.stdout.write(f"Student created. Login: {login}")
