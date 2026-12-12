from django.contrib.auth.models import AbstractUser
from django.db import connection, models


class Account(AbstractUser):
    """A sign-in identity. Its id is auth.users.id; profiles, roles and all learning data
    live in the legacy schema and are reached through public.* functions (PLAN.md)."""

    id = models.UUIDField(primary_key=True, editable=False)
    display_name = models.CharField(max_length=160)
    student_login = models.CharField(max_length=24, unique=True, null=True, blank=True)

    def roles(self):
        if not hasattr(self, "_roles_cache"):
            with connection.cursor() as cursor:
                cursor.execute("select role::text from public.user_roles where user_id = %s", [self.pk])
                self._roles_cache = frozenset(role for (role,) in cursor.fetchall())
        return self._roles_cache

    def has_role(self, name):
        return name in self.roles()
