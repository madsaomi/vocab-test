"""Daily B2 check. Run 30 minutes after the 22:00 UTC PostgreSQL dump."""
import base64
import json
import os
import subprocess
from xml.etree import ElementTree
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


def _login(prefix):
    pair = os.environ[prefix + "_ID"] + ":" + os.environ[prefix + "_KEY"]
    return request("https://api.backblazeb2.com/b2api/v2/b2_authorize_account",
                   "Basic " + base64.b64encode(pair.encode()).decode())


def authorize():
    auth = _login("B2")
    scope = auth["allowed"]
    if scope["bucketName"] != BUCKET or scope["namePrefix"]:
        raise ValueError("wrong bucket scope")
    return auth


def versions(auth=None, bucket_id=None):
    auth = auth or authorize()
    query = {"bucketId": bucket_id or auth["allowed"]["bucketId"], "maxFileCount": 1000}
    while True:
        page = request(auth["apiUrl"] + "/b2api/v2/b2_list_file_versions",
                       auth["authorizationToken"], query)
        yield from page["files"]
        if not page["nextFileName"]:
            return
        query.update(startFileName=page["nextFileName"], startFileId=page["nextFileId"])


def account_bytes(auth, expected_account):
    scope = auth["allowed"]
    if (auth["accountId"] != expected_account or scope["bucketId"] or scope["namePrefix"]
            or set(scope["capabilities"]) != {"listFiles", "listBuckets"}):
        raise ValueError("Expected a metadata-only B2 usage key")
    result = request(auth["apiUrl"] + "/b2api/v2/b2_list_buckets",
                     auth["authorizationToken"], {"accountId": auth["accountId"]})
    return sum(item["contentLength"] for bucket in result["buckets"]
               for item in versions(auth, bucket["bucketId"]))


def unmetered_buckets():
    # B2 exposes listAllBucketNames through S3 even for a prefix-restricted key.
    key = os.environ["B2_INVENTORY_ID"] + ":" + os.environ["B2_INVENTORY_KEY"]
    if any(c in key for c in '\r\n"\\'):
        raise ValueError("invalid inventory credentials")
    result = subprocess.run(
        ["curl", "-q", "--fail", "--silent", "--config", "-", "--aws-sigv4",
         "aws:amz:eu-central-003:s3", "https://s3.eu-central-003.backblazeb2.com/"],
        input=f'user = "{key}"\n', text=True, capture_output=True, check=True, timeout=30,
    )
    names = {e.text for e in ElementTree.fromstring(result.stdout).findall(".//{*}Bucket/{*}Name")}
    if BUCKET not in names:
        raise ValueError("backup bucket missing")
    return names != {BUCKET}


def alerts(files, now, account_total=None):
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
    if account_total is not None:
        used = account_total
    if used >= 8_000_000_000:
        where = "В аккаунте B2" if account_total is not None else "В бакете резервных копий"
        messages.append(f"{where} занято {used / 1e9:.2f} из 10 ГБ.")
    return messages


def notify(messages):
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    result = request(f"https://api.telegram.org/bot{token}/sendMessage",
                     data={"chat_id": OWNER, "text": "Stanford Vocabulary\n" + "\n".join(messages)})
    if not result["ok"] or result["result"]["chat"]["id"] != OWNER:
        raise RuntimeError("unexpected Telegram response")


def main():
    failed = False
    total = None
    try:
        auth = authorize()
        if os.getenv("B2_USAGE_ID") or os.getenv("B2_USAGE_KEY"):
            try:
                total = account_bytes(_login("B2_USAGE"), auth["accountId"])
            except Exception:
                failed = True
        messages = alerts(versions(auth), datetime.now(UTC), total)
        if failed:
            messages.append("Не удалось подсчитать объём всех бакетов B2. Проверьте ключ учёта места.")
        elif total is None and (os.getenv("B2_INVENTORY_ID") or os.getenv("B2_INVENTORY_KEY")):
            try:
                if unmetered_buckets():
                    messages.append("В B2 есть другие бакеты. Учтены только резервные копии. Подключите ключ B2_USAGE для общего лимита.")
            except Exception:
                failed = True
                messages.append("Не удалось проверить список бакетов B2. Проверьте ключ инвентаризации.")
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
