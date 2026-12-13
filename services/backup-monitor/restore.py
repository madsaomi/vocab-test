"""Restore the most recent scheduled dump into a disposable PostgreSQL cluster."""
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import monitor
import heartbeat
import integrity


def latest(files, now):
    due = now.replace(hour=22, minute=0, second=0, microsecond=0)
    if now < due:
        due -= timedelta(days=1)
    return max(
        (f for f in files if f["action"] == "upload" and f["contentLength"] > 0
         and f["fileName"].startswith("vocab-") and f["fileName"].endswith(".dump.gz.enc")
         and due.timestamp()*1000 <= f["uploadTimestamp"] <= now.timestamp()*1000),
        key=lambda f: f["uploadTimestamp"],
    )


def download(path):
    auth = monitor.authorize()
    item = latest(monitor.versions(auth), datetime.now(UTC))
    url = auth["downloadUrl"] + "/b2api/v2/b2_download_file_by_id?" + urlencode({"fileId": item["fileId"]})
    req = Request(url, headers={"Authorization": auth["authorizationToken"]})
    with urlopen(req, timeout=90) as response, path.open("wb") as output:
        shutil.copyfileobj(response, output)
    with path.open("rb") as source:
        if (path.stat().st_size != item["contentLength"] or
                hashlib.file_digest(source, "sha1").hexdigest() != item["contentSha1"].removeprefix("unverified:")):
            raise ValueError("archive checksum")
    print("B2 checksum OK", item["uploadTimestamp"], path.stat().st_size)
    return item["fileName"]


def run(*args, password=None, timeout=300):
    # No Railway variables, production database settings or bot token in child processes.
    return subprocess.run(args, check=True, timeout=timeout, env={"PATH": os.environ["PATH"], "LANG": "C.UTF-8"},
                          input=password, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout


def decrypt(root, filename):
    run("openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-pass", "stdin",
        "-in", root/"encrypted", "-out", root/"dump.gz", password=os.environ["BACKUP_PASSPHRASE"])
    with (root/"dump.gz").open("rb") as packed:
        manifest = integrity.read_manifest(packed, filename)
    with gzip.open(root/"dump.gz") as source, (root/"dump").open("wb") as dest:
        shutil.copyfileobj(source, dest)
    return manifest


def restore(root, manifest):
    data = root/"pg"
    run("initdb", "-D", data, "--auth-local=trust", "--auth-host=reject", "--encoding=UTF8")
    try:
        run("pg_ctl", "-D", data, "-l", root/"server.log", "-o", f"-h '' -k {root}", "-w", "start")
        db = ["-h", root, "-d", "postgres"]
        sql = ["psql", *db, "-XAt", "-v", "ON_ERROR_STOP=1", "-c"]
        run(*sql, "CREATE ROLE authenticated; CREATE ROLE anon; CREATE ROLE service_role; CREATE ROLE vocab_app;")
        run("pg_restore", *db, "--single-transaction", root/"dump", timeout=1200)
        actual = json.loads(run(*sql, integrity.SUMMARY_SQL))
        integrity.verify(manifest, actual)
        print("Legacy backup: no source counts available" if manifest is None else "Snapshot comparison OK")
        run("pg_amcheck", "-h", root, "--install-missing", "--heapallindexed", "--parent-check",
            "postgres", timeout=1200)
        print("Restore and pg_amcheck OK, tables:", len(actual["counts"]))
    finally:
        if (data/"postmaster.pid").exists():
            run("pg_ctl", "-D", data, "-m", "immediate", "-w", "stop")


def finish(run_id, status):
    try:
        heartbeat.finish(run_id, status)
    except Exception as exc:
        print("Completion marker failed:", type(exc).__name__)


def main():
    run_id = None
    try:
        run_id = heartbeat.record(datetime.now(UTC))
    except Exception as exc:
        # Keep the restore independent from the heartbeat. The watcher reports missing markers.
        print("Start marker failed:", type(exc).__name__)
    stage = "подготовка"
    try:
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            root = Path(tmp)
            stage = "поиск и загрузка свежей копии B2"
            filename = download(root/"encrypted")
            stage = "расшифровка и распаковка"
            manifest = decrypt(root, filename)
            stage = "восстановление PostgreSQL и проверка целостности"
            restore(root, manifest)
            stage = "удаление временной базы"
    except Exception as exc:
        print("Restore check failed:", stage, type(exc).__name__)
        try:
            monitor.notify([f"Сбой проверки восстановления. Этап — {stage}. Проверьте Railway restore-check."])
        except Exception:
            print("Telegram delivery failed")
        else:
            finish(run_id, "notified")
        return 1
    print("Temporary database removed")
    finish(run_id, "ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
