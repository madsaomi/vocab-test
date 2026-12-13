"""Weekly restore heartbeat. UTC Saturday 23:00 is Sunday 04:00 in Tashkent."""
import base64
import hashlib
import os
from datetime import UTC, datetime, timedelta
from urllib.request import Request, urlopen

import monitor

FIRST_CHECK = datetime(2026, 12, 19, 23, 30, tzinfo=UTC)


def scheduled(now):
    saturday = now - timedelta(days=(now.weekday() - 5) % 7)
    start = saturday.replace(hour=23, minute=0, second=0, microsecond=0)
    return start if start <= now else start - timedelta(days=7)


def marker(start):
    return f"vocab-restore-start/{start:%Y%m%dT%H%MZ}.txt"


def record(now):
    start = scheduled(now)
    if now >= start + timedelta(minutes=30):
        print("Outside the scheduled window")
        return
    # One tiny file per week, distinct from the .dump.gz.enc archive prefix/suffix.
    pair = os.environ["START_ID"] + ":" + os.environ["START_KEY"]
    auth = monitor.request("https://api.backblazeb2.com/b2api/v2/b2_authorize_account",
                           "Basic " + base64.b64encode(pair.encode()).decode())
    scope = auth["allowed"]
    name = marker(start)
    if scope["bucketName"] != monitor.BUCKET or not name.startswith(scope["namePrefix"] or ""):
        raise ValueError("wrong bucket")
    target = monitor.request(auth["apiUrl"] + "/b2api/v2/b2_get_upload_url",
                             auth["authorizationToken"], {"bucketId": scope["bucketId"]})
    body = now.isoformat().encode()
    headers = {"Authorization": target["authorizationToken"], "X-Bz-File-Name": name,
               "Content-Type": "text/plain", "X-Bz-Content-Sha1": hashlib.sha1(body).hexdigest()}
    with urlopen(Request(target["uploadUrl"], data=body, headers=headers), timeout=15) as response:
        if response.status != 200:
            raise RuntimeError("upload failed")
    print("Restore start recorded")


def check(now):
    start = scheduled(now)
    if now < start + timedelta(minutes=30):
        raise ValueError("too early")
    label = (start + timedelta(hours=5)).strftime("%d.%m.%Y")
    try:
        found = any(f["fileName"] == marker(start) and f["action"] == "upload"
                    and f["contentLength"] > 0 and start.timestamp()*1000 <= f["uploadTimestamp"]
                    <= (start + timedelta(minutes=30)).timestamp()*1000 for f in monitor.versions())
    except Exception:
        return f"{label}: не удалось проверить запуск restore-check. Проверьте B2 и Railway restore-watch."
    if not found:
        return (f"{label}: нет отметки запуска restore-check с 04:00 до 04:30 по Ташкенту. "
                "Проверьте расписание и логи Railway, а также запись отметки в B2.")


def main():
    now = datetime.now(UTC)
    if now < FIRST_CHECK:
        print("First monitored run is 2026-12-20 in Tashkent")
        return
    message = check(now)
    if message:
        try:
            monitor.notify([message])
        except Exception:
            raise SystemExit("Owner alert failed") from None
        print("Owner notified")
    else:
        print("Restore start confirmed")


if __name__ == "__main__":
    main()
