import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import heartbeat as h


class WatchTest(unittest.TestCase):
    start = datetime(2026, 12, 19, 23, tzinfo=UTC)
    due = start + timedelta(minutes=30)

    def test_week(self):
        self.assertEqual(h.scheduled(self.due), self.start)
        self.assertEqual(h.scheduled(self.start - timedelta(seconds=1)), self.start - timedelta(days=7))

    @patch("heartbeat.monitor.versions")
    def test_fresh(self, versions):
        entry = dict(fileName=h.marker(self.start), action="upload", contentLength=32,
                     uploadTimestamp=self.start.timestamp()*1000 + 60000)
        versions.return_value = [entry]
        self.assertIsNone(h.check(self.due))
        for change in [dict(fileName=h.marker(self.start-timedelta(days=7))), dict(action="hide"),
                       dict(contentLength=0), dict(uploadTimestamp=self.due.timestamp()*1000+1)]:
            versions.return_value = [entry | change]
            self.assertIn("нет отметки", h.check(self.due))

    @patch("heartbeat.monitor.versions", side_effect=TimeoutError)
    def test_outage(self, versions):
        self.assertIn("не удалось проверить", h.check(self.due))

    @patch.dict("os.environ", TELEGRAM_BOT_TOKEN="fake")
    @patch("heartbeat.monitor.request")
    @patch("heartbeat.monitor.versions", return_value=[])
    @patch("heartbeat.datetime")
    def test_missed(self, clock, versions, send):
        clock.now.return_value = self.due
        send.return_value = {"ok": True, "result": {"chat": {"id": 8804738116}}}
        h.main()
        send.assert_called_once()
        data = send.call_args.kwargs["data"]
        self.assertEqual(data["chat_id"], 8804738116)
        self.assertIn("20.12.2026", data["text"])

    @patch("heartbeat.monitor.notify")
    @patch("heartbeat.check", return_value=None)
    @patch("heartbeat.datetime")
    def test_silent(self, clock, check, notify):
        clock.now.return_value = self.due
        h.main()
        check.assert_called_once()
        notify.assert_not_called()
