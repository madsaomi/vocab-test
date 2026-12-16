"""Whole lessons with broken connections on the disposable compose.real.yaml stand.

lesson.py seed             1000 students, 40 groups, a known password
lesson.py lesson 0 300 60  students 0-299 arrive over 60 s; repeat with other students
lesson.py class 25         one class signs in from one address
"""
import asyncio
import json
import math
import os
import random
import re
import statistics
import sys
import time
from collections import Counter, defaultdict
from html import unescape
from urllib.parse import urlencode

import django

os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "1"  # setup and verification queries only
django.setup()

from django.conf import settings
from django.db import connection

from apps.accounts.models import Account

if not settings.DEBUG or settings.DATABASES["default"]["HOST"] != "db" or os.environ.get("BENCH_DISPOSABLE") != "yes":
    raise SystemExit("Only run on the disposable compose.real.yaml database")

PASSWORD = "LocalVocabulary123!"  # the fixture password of seed.sql
TARGET = os.environ["TARGET"]
GROUP = "5ca1e000-0000-4000-9000-{:012d}"
timings, codes, notes = defaultdict(list), defaultdict(Counter), Counter()


def seed():
    from django.contrib.auth.hashers import make_password
    from django.core.management import call_command

    from apps.core.management.commands import seed_scale as s

    class NotStartedToday(random.Random):
        def choices(self, population, *args, **kwargs):
            if population == ["done", "progress", "none"]:
                return ["none"]
            return super().choices(population, *args, **kwargs)

    s.random.Random = NotStartedToday
    s.STUDENT_COUNT, s.GROUPS, s.GUARDIAN_SHARE = 1000, [(f"Группа {i + 1}", 25) for i in range(40)], 0
    s._unique_names = lambda count: [f"{s._full_name(i)} {i}" for i in range(count)]
    call_command("load_seed", demo=True)
    call_command("seed_scale")
    with connection.cursor() as c:
        # The site must issue today's work itself, under load.
        today = "(select id from assignments where student_id::text like '5ca1e000-%' and assigned_on=(now() at time zone 'Asia/Tashkent')::date)"
        c.execute(f"delete from assignment_items where assignment_id in {today}")
        c.execute(f"delete from assignments where id in {today}")
        print("today's assignments removed", c.rowcount)
    Account.objects.filter(email__startswith="student-scale-").update(password=make_password(PASSWORD))
    teachers()


def teachers():
    """Ten teachers with four groups each; the seed gives all forty to one."""
    from django.contrib.auth.hashers import make_password
    with connection.cursor() as c:
        for n in range(10):
            uid, email = f"7eac4e00-0000-4000-8000-{n:012d}", f"teacher-{n}@example.test"
            c.execute("insert into auth.users (id, email) values (%s, %s)", [uid, email])
            c.execute("insert into profiles (id, display_name) values (%s, %s)", [uid, f"Учитель {n + 1}"])
            c.execute("insert into user_roles (user_id, role) values (%s, 'teacher')", [uid])
            Account.objects.create(id=uid, username=email, email=email, password=make_password(PASSWORD))
            c.execute("update teacher_groups set teacher_id=%s where group_id=any(%s::uuid[])",
                      [uid, [GROUP.format(n * 4 + i + 1) for i in range(4)]])


class Browser:
    def __init__(self, ip):
        self.ip, self.cookies = ip, {}

    async def send(self, label, path, form=None, drop=False):
        """One request. drop: the connection dies after sending, before any answer is read."""
        body = b""
        head = [f"{'GET' if form is None else 'POST'} {path} HTTP/1.1", "Host: localhost", "Connection: close",
                "X-Forwarded-Proto: https", f"X-Real-IP: {self.ip}",
                "Cookie: " + "; ".join(f"{k}={v}" for k, v in self.cookies.items())]
        if form is not None:
            body = urlencode({**form, "csrfmiddlewaretoken": self.cookies.get("csrftoken", "")}).encode()
            head += ["Origin: https://localhost", "Content-Type: application/x-www-form-urlencoded",
                     f"Content-Length: {len(body)}"]
        start, writer, code, location, text = time.monotonic(), None, "", "", ""
        try:
            async with asyncio.timeout(75):
                reader, writer = await asyncio.open_connection(TARGET, 8000)
                writer.write("\r\n".join(head).encode() + b"\r\n\r\n" + body)
                await writer.drain()
                if drop:
                    await asyncio.sleep(random.choice([0, 0.005, 0.02, 0.05]))
                    writer.transport.abort()
                    return "dropped", "", ""
                raw, _, page = (await reader.read()).partition(b"\r\n\r\n")
            lines = raw.decode("latin1").split("\r\n")
            code, text = lines[0].split(" ")[1], page.decode(errors="replace")
            for line in lines[1:]:
                key, _, value = line.partition(": ")
                if key.lower() == "set-cookie":
                    name, _, rest = value.partition("=")
                    self.cookies[name] = rest.split(";")[0]
                elif key.lower() == "location":
                    location = value
        except (OSError, TimeoutError, IndexError) as exc:
            code = type(exc).__name__
        finally:
            if writer:
                writer.close()
        timings[label].append(time.monotonic() - start)
        codes[label][code] += 1
        return code, location, text

    async def get(self, label, path):
        """A page load that a person would retry."""
        for _ in range(5):
            code, location, text = await self.send(label, path)
            if code == "200":
                return text
            if code == "302" and location != path:
                path = location
                continue
            await asyncio.sleep(2)
        notes["gave up on " + label] += 1
        raise RuntimeError(f"{label}: {code}")

    async def login(self, email):
        await self.get("login page", "/login/")
        code, _, _ = await self.send("login", "/login/", {"username": email, "password": PASSWORD})
        if code != "302":
            raise RuntimeError(f"login {code}")


async def student(index, words, sent, arrive):
    rng = random.Random(index)
    await asyncio.sleep(rng.uniform(0, arrive))
    me = Browser(f"10.0.{index // 25}.1")  # one address per class
    await me.login(f"student-scale-{index + 1:03d}@example.test")
    home = await me.get("home", "/")
    # The newest assignment is today's; older unfinished ones may be listed as well.
    found = await asyncio.to_thread(today_assignment, index)
    if not found or found not in home:
        raise RuntimeError("no assignment for today on the home page")
    path = f"/assignments/{found}/check/"
    await me.get("cards", f"/assignments/{found}/study/")
    await asyncio.sleep(rng.uniform(5, 15))
    step = {"question": 0, "step": "start"}
    for _ in range(80):
        drop = rng.random() < 0.08
        code, _, _ = await me.send("answer", path, step, drop)
        if code != "302":
            notes["connection lost" if drop else "answer failed"] += 1
            await asyncio.sleep(rng.uniform(1, 5))
            if rng.random() < 0.5:  # drafts.js sends the saved answer again; others just reload
                await me.send("answer", path, step)
                notes["answer sent again"] += 1
        page = await me.get("question", path)
        if "s-result" in page:
            notes["lessons finished"] += 1
            return
        if 'value="start"' in page:  # the first tap was lost
            step = {"question": 0, "step": "start"}
            continue
        question = int(re.search(r'name="question" value="(\d+)"', page)[1])
        if "Напишите по-английски" in page:
            await asyncio.sleep(rng.uniform(3, 9))
            prompt = unescape(re.search(r'class="prompt-word">\s*([^<]+?)\s*<', page)[1])
            answer = words[prompt] if rng.random() < 0.9 else "dontknow"
            # A reload may show the same question; the first answer that arrived must win.
            sent[found].setdefault(question, set()).add(answer)
            step = {"question": question, "step": "write", "answer": answer}
        elif "Скажите по-английски" in page:
            await asyncio.sleep(rng.uniform(1, 3))
            step = {"question": question, "step": "unavailable"}
        else:
            await asyncio.sleep(rng.uniform(1, 3))
            step = {"question": question, "step": "next"}
    raise RuntimeError("lesson did not finish")


def today_assignment(index):
    with connection.cursor() as c:
        c.execute("select id::text from assignments where student_id=%s::uuid and "
                  "assigned_on=(now() at time zone 'Asia/Tashkent')::date",
                  [f"5ca1e000-0000-4000-8000-{index + 1:012d}"])
        row = c.fetchone()
    connection.close()
    return row and row[0]


async def staff(role, paths, number):
    me = Browser(f"10.9.{number}.1")
    await me.login(f"{role}@example.test")
    while True:
        for path in paths:
            await me.send(role.split("-")[0] + " pages", path)
            await asyncio.sleep(random.uniform(3, 8))


def report():
    for label, values in timings.items():
        values.sort()
        print(f"{label:14} {len(values):6} {dict(codes[label])} p50 {statistics.median(values):.2f} "
              f"p95 {values[math.ceil(.95 * len(values)) - 1]:.2f} max {values[-1]:.2f}")
    print(dict(notes))


async def lesson(first, count, arrive):
    with connection.cursor() as c:
        c.execute("select content->>'translation', content->>'word' from word_versions")
        words = dict(c.fetchall())
    connection.close()
    sent = defaultdict(dict)
    people = [asyncio.create_task(staff(f"teacher-{i}", ["/teacher/", f"/teacher/groups/{GROUP.format(i * 4 + 1)}/"], i))
              for i in range(10)]
    people += [asyncio.create_task(staff("manager", ["/manager/", "/manager/debtors/"], 100))]
    people += [asyncio.create_task(staff("admin", ["/admin/", "/admin/students/"], 101))]
    start = time.monotonic()
    results = await asyncio.gather(*(student(i, words, sent, arrive) for i in range(first, first + count)),
                                   return_exceptions=True)
    print("students", count, "seconds", round(time.monotonic() - start))
    print("problems", dict(Counter(repr(r) for r in results if r)))
    for task in people:
        task.cancel()
    print("staff stopped early", [repr(r) for r in await asyncio.gather(*people, return_exceptions=True)
                                  if not isinstance(r, asyncio.CancelledError)])
    report()
    verify(sent, count)


def verify(sent, count):
    with connection.cursor() as c:
        c.execute("select assignment_id::text, question, raw_answer from assignment_check_questions "
                  "where assignment_id=any(%s::uuid[])", [list(sent)])
        saved = c.fetchall()
        c.execute("select count(*) filter (where completed_at is not null), count(*) from assignments "
                  "where id=any(%s::uuid[])", [list(sent)])
        completed, total = c.fetchone()
        c.execute("select count(*) from (select student_id from assignments where assigned_on="
                  "(now() at time zone 'Asia/Tashkent')::date group by 1 having count(*)>1) d")
        doubled = c.fetchone()[0]
    wrong = [row for row in saved if row[2] not in sent[row[0]].get(row[1], ())]
    print("answers saved", len(saved), "lost or changed", len(wrong), "| assignments", total,
          "completed", completed, "| students with a duplicate assignment", doubled)
    if wrong or total != count or doubled:
        raise SystemExit("Lesson run incomplete")


async def one_class(count):
    async def enter(index):
        await Browser("10.50.0.1").login(f"student-scale-{index + 1:03d}@example.test")
    start = time.monotonic()
    results = await asyncio.gather(*(enter(i) for i in range(count)), return_exceptions=True)
    print("one address:", count, "students, all in after", round(time.monotonic() - start, 1), "s, problems",
          dict(Counter(repr(r) for r in results if r)))
    report()


if __name__ == "__main__":
    command, *numbers = sys.argv[1:]
    numbers = [int(n) for n in numbers]
    if command == "seed":
        seed()
    else:
        asyncio.run({"lesson": lesson, "class": one_class}[command](*numbers))
