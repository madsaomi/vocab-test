"""Disposable Compose stack only. Run once per seed, with a local Vosk service."""
import asyncio
import base64
import io
import json
import math
import secrets
import statistics
import time
import uuid
import wave
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlencode

from home_burst import Account, connection, sessions, settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.test.client import BOUNDARY, MULTIPART_CONTENT, encode_multipart

timings = defaultdict(list)
codes = defaultdict(Counter)


def prepare():
    if (settings.PRONUNCIATION_PROVIDER != "vosk" or
            settings.VOSK_SERVICE_URL != "http://mixed-voice:8000" or
            settings.TELEGRAM_NOTIFICATIONS_ENABLED == "true"):
        raise SystemExit("Expected a local voice service and notifications disabled")
    cookies = sessions()
    ids = list(Account.objects.filter(email__startswith="student-scale-",
               email__endswith="@example.test").order_by("id").values_list("pk", flat=True))
    with transaction.atomic(), connection.cursor() as c:
        c.execute("""
            insert into assignments(student_id,group_id,assigned_on,study_day,deadline_at)
            select student_id,group_id,max(assigned_on)+1,max(study_day)+1,now()+interval '1 day'
            from assignments where student_id=any(%s) group by student_id,group_id
            returning student_id,id
        """, [ids])
        targets = dict(c.fetchall())
        c.execute("""
            insert into assignment_items(assignment_id,position,word_version_id)
            select a.id,i.position,i.word_version_id from assignments a
            join assignments prev on prev.student_id=a.student_id and prev.group_id=a.group_id
              and prev.study_day=a.study_day-1
            join assignment_items i on i.assignment_id=prev.id where a.id=any(%s)
        """, [list(targets.values())])
        c.execute("insert into assignment_checks(assignment_id,current_question,started_at) select unnest(%s),1,now()",
                  [list(targets.values())])
        c.execute("""
            insert into assignment_check_questions(assignment_id,question,item_position)
            select assignment_id,row_number() over(partition by assignment_id order by random()),position
            from assignment_items where assignment_id=any(%s)
        """, [list(targets.values())])
        c.execute("""
            select q.assignment_id,v.content->>'word' from assignment_check_questions q
            join assignment_items i on i.assignment_id=q.assignment_id and i.position=q.item_position
            join word_versions v on v.id=i.word_version_id
            where q.assignment_id=any(%s) and q.question=1
        """, [list(targets.values())])
        words = dict(c.fetchall())
        if len(words) != 1000:
            raise RuntimeError("Expected 1000 distinct checks")
    connection.close()
    return [(cookie, targets[u], words[targets[u]]) for cookie, u in zip(cookies, ids)]


async def http(label, cookie, path="/", body=b"", mime="application/x-www-form-urlencoded"):
    token = secrets.token_hex(16)
    method = "POST" if body else "GET"
    headers = (f"{method} {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n"
               f"Cookie: {settings.SESSION_COOKIE_NAME}={cookie}; {settings.CSRF_COOKIE_NAME}={token}\r\n"
               f"X-CSRFToken: {token}\r\nContent-Type: {mime}\r\nContent-Length: {len(body)}\r\n\r\n")
    start = time.monotonic()
    writer = None
    try:
        async with asyncio.timeout(75):
            reader, writer = await asyncio.open_connection("127.0.0.1", 8000)
            writer.write(headers.encode() + body)
            await writer.drain()
            response = await reader.read()
            code = response.split(b" ", 2)[1].decode()
            if path == "/" and code == "200" and "Сегодня".encode() not in response:
                code = "unexpected"
    except (OSError, TimeoutError, IndexError) as exc:
        code = type(exc).__name__
    finally:
        if writer:
            writer.close()
    timings[label].append(time.monotonic() - start)
    codes[label][code] += 1
    return code


def wav(data):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as f:
        f.setparams((1, 2, 16000, 0, "NONE", "NONE"))
        f.writeframes(base64.b64decode(data))
    return buf.getvalue()


async def run(rows, audio):
    slots = asyncio.Semaphore(4)

    async def student(index, cookie, target, word):
        if await http("home", cookie) != "200":
            return
        form = urlencode(dict(step="write", question=1, answer=word)).encode()
        if await http("write", cookie, f"/assignments/{target}/check/", form) != "302":
            return
        if index % 10 == 0:
            start = time.monotonic()
            async with slots:
                timings["voice_queue"].append(time.monotonic()-start)
                body = encode_multipart(BOUNDARY, dict(
                    session_kind="check", session_id=str(target), round_number="0", question="1",
                    attempt_key=str(uuid.uuid4()),
                    audio=SimpleUploadedFile("voice.wav", audio[word], "audio/wav")))
                await http("voice", cookie, "/api/sessions/pronunciation", body, MULTIPART_CONTENT)
        await http("return", cookie)

    start = time.monotonic()
    await asyncio.gather(*(student(i, *row) for i, row in enumerate(rows)))
    print("total", round(time.monotonic()-start, 3))
    for label, values in timings.items():
        print(label, len(values), dict(codes[label]), "p50", round(statistics.median(values), 3),
              "p95", round(sorted(values)[math.ceil(.95*len(values))-1], 3))


def verify(rows):
    with connection.cursor() as c:
        c.execute("""
            select a.id,a.student_id,q.raw_answer from assignments a
            join assignment_check_questions q on q.assignment_id=a.id
            where a.id=any(%s) and q.question=1 and q.answered_at is not null
        """, [[row[1] for row in rows]])
        answers = c.fetchall()
        c.execute("""
            select r.session_id,r.provider,r.status,r.reason from pronunciation_results r
            join assignments a on a.id=r.session_id and a.student_id=r.student_id
            where r.session_id=any(%s) and r.session_kind='check' and r.question=1
        """, [[row[1] for row in rows]])
        voices = c.fetchall()
    print("saved", len(answers), "distinct students", len({u for _, u, _ in answers}))
    print("speech", Counter(row[1:] for row in voices))
    if ({(a, w) for a, _, w in answers} != {(a, w) for _, a, w in rows}
            or len({u for _, u, _ in answers}) != len(rows)
            or len(voices) != len(rows[::10])
            or {a for a, p, s, _ in voices if p == "vosk" and s in ("correct", "issue")}
            != {a for _, a, _ in rows[::10]}
            or any(codes[key][code] != len(rows) for key, code in
                   (("home", "200"), ("write", "302"), ("return", "200")))
            or codes["voice"]["200"] != len(voices)):
        raise SystemExit("Mixed run incomplete")


if __name__ == "__main__":
    audio = {k: wav(v) for k, v in json.loads(Path("/tmp/words.json").read_text()).items()}
    rows = prepare()
    asyncio.run(run(rows, audio))
    verify(rows)
