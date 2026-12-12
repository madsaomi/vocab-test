import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
import monitor


class MonitorTest(unittest.TestCase):
    now = datetime(2026, 12, 12, 22, 30, tzinfo=UTC)

    def file(self, minutes=20, size=1000):
        return dict(contentLength=size, action="upload", fileName="vocab-test.dump.gz.enc",
                    uploadTimestamp=(self.now - timedelta(minutes=minutes)).timestamp()*1000)

    def test_success(self):
        self.assertEqual(monitor.alerts([self.file()], self.now), [])

    def test_missing(self):
        for files in ([], [self.file(31)], [self.file(size=0)]):
            self.assertEqual(len(monitor.alerts(files, self.now)), 1)

    def test_storage_includes_old_versions(self):
        self.assertIn("8.00", monitor.alerts([self.file(size=7999999000), self.file(1500)], self.now)[0])

    @patch.dict("os.environ", TELEGRAM_BOT_TOKEN="fake")
    @patch("monitor.request")
    def test_only_owner(self, send):
        send.return_value = {"ok": True, "result": {"chat": {"id": 8804738116}}}
        with patch("monitor.versions", side_effect=OSError):
            self.assertEqual(monitor.main(), 1)
        self.assertEqual(send.call_count, 1)
        self.assertEqual(send.call_args.kwargs["data"]["chat_id"], 8804738116)

    @patch("monitor.notify")
    @patch("monitor.versions", return_value=[])
    def test_missing_notifies(self, files, notify):
        monitor.main()
        notify.assert_called_once()
