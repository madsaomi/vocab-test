import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import restore


class CompletenessTest(unittest.TestCase):
    def setUp(self):
        import integrity
        self.integrity = integrity
        self.source = {"counts": dict.fromkeys(integrity.TABLES, 1),
                       "migrations": sorted(integrity.MIGRATIONS)}

    def test_missing_table_even_when_source_agrees(self):
        del self.source["counts"]["public.assignments"]
        with self.assertRaises(ValueError):
            self.integrity.verify(self.source, self.source)

    def test_missing_migration_even_when_source_agrees(self):
        self.source["migrations"].remove("student_port.0011_dictionary_publish")
        with self.assertRaises(ValueError):
            self.integrity.verify(self.source, self.source)

    def test_compare_matching_snapshot_including_newer_migrations(self):
        self.integrity.verify(self.source, self.source)
        with self.assertRaises(ValueError):
            self.integrity.verify(self.source, dict(self.source, counts={**self.source["counts"], "public.profiles": 0}))
        with self.assertRaises(ValueError):
            self.integrity.verify(self.source, dict(self.source, migrations=self.source["migrations"] + ["new.0001"]))

    def test_legacy_only_without_manifest(self):
        import gzip
        import io
        packed = gzip.compress(b"PGDMP")
        self.assertIsNone(self.integrity.read_manifest(io.BytesIO(packed), "vocab-date-tmp.1.dump.gz.enc"))
        with self.assertRaises(ValueError):
            self.integrity.read_manifest(io.BytesIO(packed), "vocab-date-v1.tmp.1.dump.gz.enc")
        self.integrity.verify(None, self.source)


class RestoreTest(unittest.TestCase):
    def setUp(self):
        record = patch("restore.heartbeat.record", return_value="run-id")
        finish = patch("restore.heartbeat.finish")
        self.addCleanup(record.stop)
        self.addCleanup(finish.stop)
        record.start()
        self.finish = finish.start()

    def test_no_fallback_to_yesterday(self):
        now = datetime(2026, 12, 12, 23, tzinfo=UTC)
        old = dict(fileName="vocab-old.dump.gz.enc", action="upload", contentLength=1,
                   uploadTimestamp=(now - timedelta(days=1)).timestamp()*1000)
        with self.assertRaises(ValueError):
            restore.latest([old], now)
        fresh = dict(old, uploadTimestamp=now.timestamp()*1000)
        self.assertEqual(restore.latest([fresh, old], now), fresh)

    @patch("restore.monitor.notify")
    @patch("restore.download")
    @patch("restore.decrypt")
    @patch("restore.restore")
    def test_cleanup_and_silence(self, check, decrypt, download, notify):
        self.assertEqual(restore.main(), 0)
        self.assertFalse(check.call_args.args[0].exists())
        notify.assert_not_called()
        self.finish.assert_called_once_with("run-id", "ok")

    @patch("restore.monitor.notify", side_effect=RuntimeError)
    @patch("restore.download", side_effect=RuntimeError)
    def test_delivery_failure_leaves_watchdog_armed(self, download, notify):
        self.assertEqual(restore.main(), 1)
        self.finish.assert_not_called()

    @patch.dict("os.environ", TELEGRAM_BOT_TOKEN="test")
    @patch("restore.monitor.request")
    @patch("restore.download")
    @patch("restore.decrypt")
    @patch("restore.restore", side_effect=RuntimeError("private diagnostic"))
    def test_failure_owner_only(self, check, decrypt, download, send):
        send.return_value = {"ok": True, "result": {"chat": {"id": 8804738116}}}
        self.assertEqual(restore.main(), 1)
        self.assertFalse(check.call_args.args[0].exists())
        self.assertEqual(send.call_count, 1)
        data = send.call_args.kwargs["data"]
        self.assertEqual(data["chat_id"], 8804738116)
        self.assertNotIn("private diagnostic", data["text"])
        self.finish.assert_called_once_with("run-id", "notified")
