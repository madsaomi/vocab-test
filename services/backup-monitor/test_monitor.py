import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
import monitor


@patch("monitor.authorize", new=lambda: {"accountId": "demo"})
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

    @patch("monitor.request")
    def test_storage_totals_all_buckets_not_just_backups(self, request):
        auth = dict(apiUrl="https://example.invalid", authorizationToken="test",
                    accountId="demo", allowed=dict(bucketId=None, namePrefix=None,
                    capabilities=["listFiles", "listBuckets"]))
        request.side_effect = [
            {"buckets": [{"bucketId":"a"}, {"bucketId":"b"}]},
            {"files":[self.file(size=6_000_000_000)], "nextFileName":None},
            {"files":[self.file(size=2_000_000_000)], "nextFileName":None},
        ]
        total = monitor.account_bytes(auth, "demo")
        self.assertEqual(total, 8_000_000_000)
        messages = monitor.alerts([], self.now, total)
        self.assertEqual(len(messages), 2)
        self.assertIn("8.00", messages[1])

    def test_reject_partial_or_download_capable_usage_key(self):
        for scope in [dict(bucketId="one"), dict(namePrefix="a"),
                      dict(capabilities=["listFiles", "listBuckets", "readFiles"])]:
            allowed = dict(bucketId=None, namePrefix=None, capabilities=["listFiles","listBuckets"])
            with self.assertRaises(ValueError):
                monitor.account_bytes(dict(allowed=allowed | scope, accountId="demo"), "demo")

    @patch.dict("os.environ", B2_INVENTORY_ID="demo", B2_INVENTORY_KEY="test")
    @patch("subprocess.run")
    def test_inventory_detects_unmetered_buckets(self, run):
        run.return_value.stdout = "<Buckets xmlns='urn:s3'><Bucket><Name>" + monitor.BUCKET + "</Name></Bucket></Buckets>"
        self.assertFalse(monitor.unmetered_buckets())
        run.return_value.stdout = run.return_value.stdout.replace("</Buckets>", "<Bucket><Name>extra</Name></Bucket></Buckets>")
        self.assertTrue(monitor.unmetered_buckets())
        run.return_value.stdout = "<Error/>"
        with self.assertRaises(ValueError):
            monitor.unmetered_buckets()
