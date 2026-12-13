"""Daily B2 check. Run 30 minutes after the 22:00 UTC PostgreSQL dump."""
import base64
import json
import os
from datetime import UTC, datetime, timedelta
from urllib.request import Request, urlopen

OWNER = 8804738116
BUCKET = "stanford-vocab-fcec0675-db"


def request(url, auth=None, data=None):
    headers = {"Content-Type": "application/json"}
    if auth:
        headers["Authorization"] = auth
    body = json.dumps(data).encode() if data is not None else None
    with urlopen(Request(url, body, headers), timeout=30) as response:
        return json.load(response)


def authorize():
    pair = os.environ["B2_ID"] + ":" + os.environ["B2_KEY"]
    auth = request("https://api.backblazeb2.com/b2api/v2/b2_authorize_account",
                   "Basic " + base64.b64encode(pair.encode()).decode())
    scope = auth["allowed"]
    if scope["bucketName"] != BUCKET or scope["namePrefix"]:
        raise ValueError("wrong bucket scope")
    return auth


def versions(auth=None):
    auth = auth or authorize()
    query = {"bucketId": auth["allowed"]["bucketId"], "maxFileCount": 1000}
    while True:
        page = request(auth["apiUrl"] + "/b2api/v2/b2_list_file_versions",
                       auth["authorizationToken"], query)
        yield from page["files"]
        if not page["nextFileName"]:
            return
        query.update(startFileName=page["nextFileName"], startFileId=page["nextFileId"])


def alerts(files, now):
    due = now.replace(hour=22, minute=0, second=0, microsecond=0)
    if now < due + timedelta(minutes=30):
        due -= timedelta(days=1)
    used = 0
    fresh = False
    for item in files:
        size = item["contentLength"]
        used += size
        name = item["fileName"]
        if (item["action"] == "upload" and size > 0 and name.startswith("vocab-")
                and name.endswith(".dump.gz.enc")
                and due.timestamp() * 1000 <= item["uploadTimestamp"] <= now.timestamp() * 1000):
            fresh = True
    messages = []
    if not fresh:
        messages.append("После 03:00 по Ташкенту в B2 нет новой копии. Проверьте логи Railway backup.")
    if used >= 8_000_000_000:
        messages.append(f"В бакете резервных копий занято {used / 1e9:.2f} из 10 ГБ.")
    return messages


def notify(messages):
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    result = request(f"https://api.telegram.org/bot{token}/sendMessage",
                     data={"chat_id": OWNER, "text": "Stanford Vocabulary\n" + "\n".join(messages)})
    if not result["ok"] or result["result"]["chat"]["id"] != OWNER:
        raise RuntimeError("unexpected Telegram response")


def main():
    failed = False
    try:
        messages = alerts(versions(), datetime.now(UTC))
    except Exception:
        failed = True
        messages = ["Не удалось проверить резервные копии и место в B2. Проверьте доступ backup-monitor."]
    if messages:
        try:
            notify(messages)
        except Exception:
            raise SystemExit("Telegram delivery failed") from None
    print("Owner notified" if messages else "Backup and storage OK")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
