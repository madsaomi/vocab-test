"""Per-worker limits for HTTP concurrency and the Django PostgreSQL pool."""
import asyncio

from django.core.exceptions import ImproperlyConfigured

from apps.core.csp import HEALTHCHECK_ROUTE


def web_capacity(env):
    try:
        limit = int(env.get("WEB_INFLIGHT", "16"))
        if limit < 1:
            raise ValueError
    except ValueError as exc:
        raise ImproperlyConfigured("WEB_INFLIGHT must be a positive integer") from exc
    return {"min_size": 1, "max_size": limit + 1, "timeout": 5, "max_idle": 60}, limit


class RequestGate:
    """Bound work before Django starts a thread-sensitive context per request."""

    def __init__(self, app, limit, *, wait=45, queue=768):
        self.app = app
        self.slots = asyncio.Semaphore(limit)
        self.health = asyncio.Semaphore(1)
        self.capacity = limit + queue
        self.wait = wait
        self.pending = 0

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        probe = scope["path"] == "/" + HEALTHCHECK_ROUTE
        if not probe and self.pending >= self.capacity:
            return await self.unavailable(send)
        if not probe:
            self.pending += 1
        try:
            slots = self.health if probe else self.slots
            try:
                async with asyncio.timeout(1 if probe else self.wait):
                    await slots.acquire()
            except TimeoutError:
                return await self.unavailable(send)
            try:
                return await self.app(scope, receive, send)
            finally:
                slots.release()
        finally:
            if not probe:
                self.pending -= 1

    @staticmethod
    async def unavailable(send):
        await send({"type": "http.response.start", "status": 503, "headers": [
            (b"retry-after", b"2"), (b"cache-control", b"no-store"),
            (b"content-type", b"text/plain; charset=utf-8"),
        ]})
        await send({"type": "http.response.body",
                    "body": "Сайт занят. Повторите попытку через несколько секунд.".encode()})
