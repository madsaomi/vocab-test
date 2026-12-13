import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import restore


class RestoreTest(unittest.TestCase):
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
