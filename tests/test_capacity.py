import asyncio
from unittest import IsolatedAsyncioTestCase, TestCase

from django.core.exceptions import ImproperlyConfigured

from config.capacity import RequestGate, web_capacity


class BudgetTests(TestCase):
    def test_default_pool_leaves_health_slot(self):
        pool, limit = web_capacity({})
        self.assertEqual(pool["max_size"], limit + 1)
        self.assertLessEqual(pool["min_size"], limit)

    def test_invalid_budget_stops_startup(self):
        for bad in ("-1", "0", "NaN", "1.2"):
            with self.subTest(bad=bad), self.assertRaises(ImproperlyConfigured):
                web_capacity({"WEB_INFLIGHT": bad})


class GateTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.started = asyncio.Event()
        self.finish = asyncio.Event()
        self.events = []
        self.gate = RequestGate(self.app, 1, wait=0.1, queue=1)

    async def send(self, event):
        self.events.append(event)

    async def app(self, scope, receive, send):
        if scope.get("path") == "/busy":
            self.started.set()
            await self.finish.wait()
        await send({"type": "http.response.start", "status": 200})

    async def request(self, path):
        await self.gate({"type": "http", "path": path}, None, self.send)

    async def hold(self):
        task = asyncio.create_task(self.request("/busy"))
        await self.started.wait()
        return task

    async def test_timeout_and_health(self):
        task = await self.hold()
        await self.request("/healthz")
        await self.request("/")
        self.assertEqual([e.get("status") for e in self.events], [200, 503, None])
        self.assertIn((b"retry-after", b"2"), self.events[1]["headers"])
        self.finish.set()
        await task

    async def test_full_queue_and_cancellation_release(self):
        task = await self.hold()
        queued = asyncio.create_task(self.request("/"))
        await asyncio.sleep(0)
        await self.request("/")
        self.assertEqual(self.events[0]["status"], 503)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        await queued
        self.assertEqual(self.events[-1]["status"], 200)
