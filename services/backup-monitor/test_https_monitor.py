import ssl
import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import https_monitor as monitor


class HTTPSChecks(unittest.TestCase):
    @patch("https_monitor.probe")
    def test_expiry_windows(self, probe):
        now = datetime(2026, 12, 17, 4, 17, tzinfo=UTC)
        for days, hour, warn in [(15, 4, False), (14, 4, True), (7, 5, False), (1, 5, True)]:
            run = now.replace(hour=hour)
            probe.return_value = run + timedelta(days=days)
            self.assertEqual(bool(monitor.check("host", "host", run)), warn)

    @patch("https_monitor.notify")
    @patch("https_monitor.time.sleep")
    @patch("https_monitor.probe")
    def test_failure_grouped_and_other_routes_checked(self, probe, sleep, notify):
        good = datetime.now(UTC) + timedelta(days=45)
        probe.side_effect = [ssl.SSLError("invalid")] * 3 + [good] * 3
        with self.assertRaises(SystemExit):
            monitor.main()
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(probe.call_count, 6)
        notify.assert_called_once()
        self.assertEqual(len(notify.call_args.args[0]), 1)

    @patch("https_monitor.notify")
    @patch("https_monitor.time.sleep")
    @patch("https_monitor.probe")
    def test_transient_failure_silent(self, probe, sleep, notify):
        probe.side_effect = [TimeoutError()] + [datetime.now(UTC) + timedelta(days=40)] * 4
        monitor.main()
        notify.assert_not_called()
        sleep.assert_called_once()
