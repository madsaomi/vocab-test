from django.test import SimpleTestCase, override_settings

from apps.accounts.login_view import _login_source, login_ip


@override_settings(RAILWAY_EDGE=True)
class CloudflareLoginTests(SimpleTestCase):
    def setUp(self):
        self.meta = {
            "REMOTE_ADDR": "100.64.0.9",
            "HTTP_HOST": "vocabulary-stanford.uz",
            "HTTP_X_REAL_IP": "172.64.1.2",
            "HTTP_CF_CONNECTING_IP": "8.8.4.4",
            "HTTP_X_FORWARDED_FOR": "9.9.9.9",
        }

    def test_students_on_same_edge_have_distinct_limits(self):
        self.assertEqual(login_ip(self.meta), "8.8.4.4")
        self.meta["HTTP_CF_CONNECTING_IP"] = "8.8.8.8"
        self.assertEqual(login_ip(self.meta), "8.8.8.8")

    def test_ipv6_www(self):
        self.meta.update(HTTP_HOST="www.vocabulary-stanford.uz:443",
                         HTTP_X_REAL_IP="2606:4700::1234",
                         HTTP_CF_CONNECTING_IP="2001:4860:4860:0:0:0:0:8888")
        self.assertEqual(login_ip(self.meta), "2001:4860:4860::8888")

    def test_direct_requests_ignore_client_headers(self):
        self.assertEqual(login_ip(dict(self.meta, HTTP_X_REAL_IP="203.0.113.8")), "203.0.113.8")
        self.assertEqual(login_ip(dict(self.meta, HTTP_HOST="demo.up.railway.app")), "172.64.1.2")
        with self.settings(RAILWAY_EDGE=False):
            self.assertEqual(login_ip(self.meta), "100.64.0.9")

    def test_railway_already_resolved_visitor(self):
        self.meta["HTTP_X_REAL_IP"] = "8.8.4.4"
        self.assertEqual(_login_source(self.meta), ("8.8.4.4", "railway-cf-match"))
        self.meta["HTTP_CF_CONNECTING_IP"] = "8.8.8.8"
        self.assertEqual(_login_source(self.meta), ("8.8.4.4", "railway"))

    def test_reject_unusable_addresses(self):
        for bad in ("", "garbage", "1.2.3.4, 8.8.8.8", "127.0.0.1", "fe80::1%eth0", "::1"):
            with self.subTest(bad=bad):
                self.assertEqual(login_ip(dict(self.meta, HTTP_CF_CONNECTING_IP=bad)), "172.64.1.2")
