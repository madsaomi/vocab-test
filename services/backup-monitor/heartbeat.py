"""Weekly restore heartbeat. UTC Saturday 23:00 is Sunday 04:00 in Tashkent."""
import base64
import hashlib
import json
import os
from datetime import UTC, datetime, timedelta
from urllib.request import Request, urlopen

import monitor

FIRST_CHECK = datetime(2026, 12, 19, 23, 30, tzinfo=UTC)
PREFIX = "vocab-restore-start/"
START_WINDOW = timedelta(minutes=30)
FINISH_WINDOW = timedelta(minutes=90)


def scheduled(now):
    saturday = now - timedelta(days=(now.weekday() - 5) % 7)
    start = saturday.replace(hour=23, minute=0, second=0, microsecond=0)
    return start if start <= now else start - timedelta(days=7)


def marker(start):
    return f"{PREFIX}{start:%Y%m%dT%H%MZ}.txt"


def record(now):
    start = scheduled(now)
    if now >= start + START_WINDOW:
        print("Outside the scheduled window")
        return
    return upload(marker(start), now)


def finish(run_id, status):
    if run_id:
        upload(f"{PREFIX}{run_id}.{status}.txt", datetime.now(UTC))


def upload(name, now):
    pair = os.environ["START_ID"] + ":" + os.environ["START_KEY"]
    auth = monitor.request("https://api.backblazeb2.com/b2api/v2/b2_authorize_account",
                           "Basic " + base64.b64encode(pair.encode()).decode())
    scope = auth["allowed"]
    if scope["bucketName"] != monitor.BUCKET or scope["namePrefix"] != PREFIX:
        raise ValueError("wrong marker key scope")
    target = monitor.request(auth["apiUrl"] + "/b2api/v2/b2_get_upload_url",
                             auth["authorizationToken"], {"bucketId": scope["bucketId"]})
    body = now.isoformat().encode()
    headers = {"Authorization": target["authorizationToken"], "X-Bz-File-Name": name,
               "Content-Type": "text/plain", "X-Bz-Content-Sha1": hashlib.sha1(body).hexdigest()}
    with urlopen(Request(target["uploadUrl"], data=body, headers=headers), timeout=15) as response:
        if response.status != 200:
            raise RuntimeError("upload failed")
        file_id = json.load(response)["fileId"]
    print("Restore marker recorded")
    return file_id


def check(now, mode="start"):
    start = scheduled(now)
    if mode not in ("start", "finish"):
        raise ValueError("invalid WATCH_MODE")
    if now < start + (START_WINDOW if mode == "start" else FINISH_WINDOW):
        raise ValueError("too early")
    label = (start + timedelta(hours=5)).strftime("%d.%m.%Y")
    # B2 lists versions by filename. A completion can appear before its start.
    runs = []
    outcomes = {}
    try:
        for f in monitor.versions():
            name = f["fileName"]
            if not name.startswith(PREFIX) or f["action"] != "upload" or f["contentLength"] <= 0:
                continue
            stamp = f["uploadTimestamp"]
            if not start.timestamp()*1000 <= stamp <= (start + FINISH_WINDOW).timestamp()*1000:
                continue
            if name == marker(start) and stamp <= (start + START_WINDOW).timestamp()*1000:
                if mode == "start":
                    return
                runs.append((f["fileId"], stamp))
            elif name.endswith((".ok.txt", ".notified.txt")):
                outcomes[name] = max(stamp, outcomes.get(name, 0))
    except Exception:
        phase, service = ("запуск", "restore-watch") if mode == "start" else ("завершение", "restore-finish")
        return f"{label}: не удалось проверить {phase} restore-check. Проверьте B2 и Railway {service}."
    if mode == "start":
        return (f"{label}: нет отметки запуска restore-check с 04:00 до 04:30 по Ташкенту. "
                "Проверьте расписание и логи Railway, а также запись отметки в B2.")
    for run_id, stamp in runs:
        if not any(outcomes.get(f"{PREFIX}{run_id}.{status}.txt", 0) >= stamp
                   for status in ("ok", "notified")):
            return (f"{label}: нет отметки завершения restore-check к 05:30 по Ташкенту. "
                    "Проверьте логи Railway и запись отметок в B2.")


def main():
    now = datetime.now(UTC)
    if now < FIRST_CHECK:
        print("First monitored run is 2026-12-20 in Tashkent")
        return
    mode = os.environ.get("WATCH_MODE", "start")
    message = check(now, mode)
    if message:
        try:
            monitor.notify([message])
        except Exception:
            raise SystemExit("Owner alert failed") from None
        print("Owner notified")
    else:
        print("No restore alert:", mode)


if __name__ == "__main__":
    main()
