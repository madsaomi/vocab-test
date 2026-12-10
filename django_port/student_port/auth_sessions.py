import uuid

from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.db import connection, transaction
from django.dispatch import receiver


@receiver(user_logged_in, dispatch_uid="student_port.create_auth_session")
def create_auth_session(sender, request, user, **kwargs):
    session_id = uuid.uuid4()
    previous_id = request.session.get("auth_session_id")

    with transaction.atomic(), connection.cursor() as cursor:
        if previous_id is not None:
            cursor.execute("delete from auth.sessions where id = %s", [previous_id])
        cursor.execute(
            """
            insert into auth.sessions (id, user_id, created_at, not_after)
            values (%s, %s, now(), now() + interval '14 days')
            """,
            [session_id, user.pk],
        )

    request.session["auth_session_id"] = str(session_id)


@receiver(user_logged_out, dispatch_uid="student_port.delete_auth_session")
def delete_auth_session(sender, request, user, **kwargs):
    session_id = request.session.get("auth_session_id")
    if session_id is not None:
        with connection.cursor() as cursor:
            cursor.execute("delete from auth.sessions where id = %s", [session_id])
