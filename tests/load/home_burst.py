"""Local-only burst test inside the disposable Compose web container."""
import asyncio
import json
import os
import statistics
import time
from collections import Counter

import django

os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
django.setup()

from django.conf import settings
from django.db import connection
from django.test import Client

from apps.accounts.models import Account


def sessions():
    if (not settings.DEBUG or settings.TELEGRAM_BOT_TOKEN
            or settings.DATABASES["default"]["HOST"] != "db"
            or os.environ.get("BENCH_DISPOSABLE") != "yes"):
        raise SystemExit("Only run on an isolated test database without Telegram")
    users = list(Account.objects.filter(
        email__startswith="student-scale-", email__endswith="@example.test"
    ).order_by("id"))
    if len(users) != 1000:
        raise SystemExit("Expected 1000 synthetic students")
    cookies = []
    for user in users:
        client = Client()
        client.force_login(user)
        cookies.append(client.cookies[settings.SESSION_COOKIE_NAME].value)
    connection.close()
    return cookies


async def request(cookie=None):
    start = time.monotonic()
    writer = None
    try:
        async with asyncio.timeout(65):
            reader, writer = await asyncio.open_connection("127.0.0.1", 8000)
            path = "/" if cookie else "/healthz"
            auth = f"Cookie: {settings.SESSION_COOKIE_NAME}={cookie}\r\n" if cookie else ""
            writer.write(f"GET {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n{auth}\r\n".encode())
            await writer.drain()
            response = await reader.read()
            code = response.split(b" ", 2)[1].decode()
            if code == "200" and cookie and "Сегодня".encode() not in response:
                code = "unexpected"
    except (OSError, TimeoutError, IndexError) as exc:
        code = type(exc).__name__
    finally:
        if writer:
            writer.close()
    return code, time.monotonic() - start


async def burst(cookies):
    n = len(cookies)
    start = time.monotonic()
    group = asyncio.gather(*(request(c) for c in cookies))
    await asyncio.sleep(0.3)
    health = await request()
    rows = await group
    latency = sorted(t for _, t in rows)
    print(json.dumps(dict(n=n, status=Counter(c for c, _ in rows),
                          seconds=round(time.monotonic()-start, 3),
                          p50=round(statistics.median(latency), 3),
                          p95=round(latency[(95*n+99)//100-1], 3),
                          health=[health[0], round(health[1], 3)])), flush=True)


async def main(cookies):
    for n in (1, 100, 250, 500, 1000, 1):
        await burst(cookies[:n])
        await asyncio.sleep(2)


if __name__ == "__main__":
    asyncio.run(main(sessions()))
