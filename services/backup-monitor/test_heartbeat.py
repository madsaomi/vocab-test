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


@patch.dict("os.environ", WATCH_MODE="finish")
class CompletionTest(unittest.TestCase):
    start = datetime(2026, 12, 19, 23, tzinfo=UTC)
    entry = dict(fileName="vocab-restore-start/20261219T2300Z.txt", fileId="run1",
                 action="upload", contentLength=32, uploadTimestamp=start.timestamp()*1000 + 60000)

    def messages(self, files, minutes=90):
        messages = []
        with patch("heartbeat.monitor.versions", return_value=files), \
             patch("heartbeat.monitor.notify", messages.extend), patch("heartbeat.datetime") as clock:
            clock.now.return_value = self.start + timedelta(minutes=minutes)
            h.main()
        return messages

    def test_stuck_after_midnight_utc(self):
        self.assertIn("завершения", " ".join(self.messages([self.entry])))
        with self.assertRaises(ValueError):
            self.messages([self.entry], 89)

    def test_no_second_missing_start_alert(self):
        self.assertEqual(self.messages([]), [])

    def test_each_start_requires_matching_terminal_marker(self):
        for status in ("ok", "notified"):
            done = dict(self.entry, fileName=f"vocab-restore-start/run1.{status}.txt", fileId="end",
                        uploadTimestamp=self.entry["uploadTimestamp"]+1000)
            self.assertEqual(self.messages([done, self.entry]), [])
            self.assertTrue(self.messages([done, self.entry, dict(self.entry, fileId="run2")]))
            for change in [dict(action="hide"), dict(contentLength=0),
                           dict(uploadTimestamp=self.entry["uploadTimestamp"]-1),
                           dict(uploadTimestamp=self.start.timestamp()*1000+5400001)]:
                self.assertTrue(self.messages([done | change, self.entry]))

    @patch.dict("os.environ", START_ID="fake", START_KEY="fake")
    @patch("heartbeat.urlopen")
    @patch("heartbeat.monitor.request")
    def test_uploads_linked_by_b2_file_id(self, request, upload):
        scope = dict(bucketName=h.monitor.BUCKET, namePrefix="vocab-restore-start/", bucketId="id")
        auth = dict(allowed=scope, apiUrl="https://example.org", authorizationToken="fake")
        target = dict(uploadUrl="https://example.org/upload", authorizationToken="fake")
        request.side_effect = [auth, target, auth, target, auth]
        response = upload.return_value.__enter__.return_value
        response.status = 200
        response.read.return_value = b'{"fileId":"run1"}'
        run_id = h.record(self.start)
        self.assertEqual(run_id, "run1")
        h.finish(run_id, "ok")
        names = [c.args[0].get_header("X-bz-file-name") for c in upload.call_args_list]
        self.assertEqual(names, [self.entry["fileName"], "vocab-restore-start/run1.ok.txt"])
        scope["namePrefix"] = "vocab-"
        with self.assertRaises(ValueError):
            h.record(self.start)
