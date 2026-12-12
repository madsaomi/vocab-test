from asgiref.sync import iscoroutinefunction, markcoroutinefunction, sync_to_async
from django.conf import settings
from django.contrib.auth import SESSION_KEY, logout
from django.db import connection
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.utils.decorators import sync_and_async_middleware

from apps.core.db import InvalidInput


def _session_is_valid(user_id, session_id):
    if session_id is None:
        return False

    with connection.cursor() as cursor:
        cursor.execute(
            """
            select exists (
                select 1
                from auth.sessions as s
                join public.profiles as p on p.id = s.user_id
                where s.id = %s
                  and s.user_id = %s
                  and (s.not_after is null or s.not_after > statement_timestamp())
                  and p.active is true
            )
            """,
            [session_id, user_id],
        )
        return cursor.fetchone()[0]


def _revoke(request, user):
    # Reuse the resolved user when logout sends its synchronous signal.
    request.user = user
    logout(request)
    if request.path_info.startswith("/api/"):
        return JsonResponse({"error": "session_revoked"}, status=401)
    return redirect(settings.LOGIN_URL)


@sync_and_async_middleware
def RevokedSessionMiddleware(get_response):
    if iscoroutinefunction(get_response):
        validate = sync_to_async(_session_is_valid)
        revoke = sync_to_async(_revoke)

        async def middleware(request):
            user = await request.auser()
            if user.is_authenticated:
                session_id = await request.session.aget("auth_session_id")
                if not await validate(user.pk, session_id):
                    return await revoke(request, user)
            elif await request.session.ahas_key(SESSION_KEY):
                # AccountBackend already rejects users with inactive profiles.
                return await revoke(request, user)
            return await get_response(request)

    else:

        def middleware(request):
            user = request.user
            if user.is_authenticated:
                if not _session_is_valid(user.pk, request.session.get("auth_session_id")):
                    return _revoke(request, user)
            elif SESSION_KEY in request.session:
                return _revoke(request, user)
            return get_response(request)

    return middleware


@sync_and_async_middleware
def NoStoreForAuthenticatedMiddleware(get_response):
    if iscoroutinefunction(get_response):

        async def middleware(request):
            authenticated = (await request.auser()).is_authenticated
            response = await get_response(request)
            if "Cache-Control" not in response.headers and (
                authenticated or await request.session.ahas_key(SESSION_KEY)
            ):
                response.headers["Cache-Control"] = "private, no-store"
            return response

    else:

        def middleware(request):
            authenticated = request.user.is_authenticated
            response = get_response(request)
            if "Cache-Control" not in response.headers and (
                authenticated or request.user.is_authenticated
            ):
                response.headers["Cache-Control"] = "private, no-store"
            return response

    return middleware


class InvalidInputMiddleware:
    """Turn a database data-exception that a view did not handle into a 400, never a 500.

    The views validate input up front (``apps.core.validation``); this is the safety net
    for anything that still reaches PostgreSQL and is rejected there (SQLSTATE class 22).
    """

    sync_capable = True
    async_capable = True

    def __init__(self, get_response):
        self.get_response = get_response
        if iscoroutinefunction(get_response):
            markcoroutinefunction(self)

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        if not isinstance(exception, InvalidInput):
            return None
        message = "Проверьте введённые данные: значение недопустимо."
        if request.path_info.startswith("/api/"):
            return JsonResponse({"error": "invalid_payload", "message": message}, status=400)
        return HttpResponse(message, status=400, content_type="text/plain; charset=utf-8")
