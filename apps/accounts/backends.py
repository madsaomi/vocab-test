from asgiref.sync import sync_to_async
from django.contrib.auth.backends import ModelBackend
from django.db import connection

from apps.accounts.models import Account


# auth.users needs an email for staff; a login is stored as an address that can never receive mail.
STAFF_SUFFIX = "@staff.invalid"


def login_account(login):
    """The account behind a login without "@": a student's, else a staff member's."""
    account = Account.objects.filter(student_login=login).first()
    if account and account.roles() == {"student"}:
        return account
    return Account.objects.filter(username=login + STAFF_SUFFIX).first()


class AccountBackend(ModelBackend):
    def authenticate(self, request, username=None, password=None, **kwargs):
        login = username if username is not None else kwargs.get(Account.USERNAME_FIELD)
        if not isinstance(login, str) or password is None:
            return None
        login = login.strip().lower()
        if "@" in login:
            if login.endswith("@students.invalid"):
                Account().set_password(password)
                return None
            return super().authenticate(request, username=login, password=password)

        account = login_account(login)
        if account is None:
            Account().set_password(password)
            return None
        if account.check_password(password) and self.user_can_authenticate(account):
            return account
        return None

    def user_can_authenticate(self, user):
        if not super().user_can_authenticate(user):
            return False

        with connection.cursor() as cursor:
            cursor.execute(
                """
                select exists (
                    select 1
                    from public.profiles p
                    join public.user_roles r on r.user_id = p.id
                    where p.id = %s and p.active
                )
                """,
                [user.pk],
            )
            return cursor.fetchone()[0]

    async def aauthenticate(self, request, username=None, password=None, **kwargs):
        return await sync_to_async(self.authenticate)(
            request, username=username, password=password, **kwargs
        )

    async def aget_user(self, user_id):
        return await sync_to_async(self.get_user)(user_id)
