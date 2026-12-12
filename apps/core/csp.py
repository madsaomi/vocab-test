from asgiref.sync import iscoroutinefunction, sync_to_async
from django.db import DatabaseError, connection
from django.http import HttpResponse
from django.utils.decorators import sync_and_async_middleware
from django.views.decorators.http import require_http_methods

HEALTHCHECK_ROUTE = "healthz"
CSP = (
    "default-src 'self'; "
    "img-src 'self' https: data:; "
    "media-src 'self' https: blob:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


@require_http_methods(["GET", "HEAD"])
def healthcheck(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("select 1")
            cursor.fetchone()
    except DatabaseError:
        response = HttpResponse("unavailable", status=503, content_type="text/plain")
    else:
        response = HttpResponse("ok", content_type="text/plain")
    response.headers["Cache-Control"] = "no-store"
    return response


@sync_and_async_middleware
def ContentSecurityPolicyMiddleware(get_response):
    # Serve the probe before session and authentication middleware, even when a
    # client includes a valid session cookie.
    healthcheck_path = f"/{HEALTHCHECK_ROUTE}"

    if iscoroutinefunction(get_response):
        probe = sync_to_async(healthcheck)

        async def middleware(request):
            if request.path_info == healthcheck_path:
                response = await probe(request)
            else:
                response = await get_response(request)
            response.headers["Content-Security-Policy"] = CSP
            return response

    else:

        def middleware(request):
            if request.path_info == healthcheck_path:
                response = healthcheck(request)
            else:
                response = get_response(request)
            response.headers["Content-Security-Policy"] = CSP
            return response

    return middleware
