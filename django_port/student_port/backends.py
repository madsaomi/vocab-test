from asgiref.sync import sync_to_async
from django.contrib.auth.backends import ModelBackend
from django.db import connection


class AccountBackend(ModelBackend):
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
