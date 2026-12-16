"""Skeptic tests for stage 7 (Railway deployment prep).

Severity convention: a plain failing test is a real defect; `expectedFailure` marks a known
low-severity gap (it turns into an "unexpected success" once the gap is fixed, so the marker
must then be removed).
"""
import asyncio
import json
import os
import re
import runpy
import secrets
import stat
import subprocess
import tempfile
import unittest
import uuid
from html.parser import HTMLParser
from io import StringIO
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote, urlsplit

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.db import ConnectionHandler, DatabaseError, InterfaceError, connection, transaction
from django.db.utils import ProgrammingError
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Account
from config.settings import BASE_DIR, database_settings

from . import test_staff
from .test_provision import ROLE, provision

DEPLOY_DIR = BASE_DIR / "deploy"
REPO_ROOT = BASE_DIR


def repo_text(name):
    path = REPO_ROOT / name
    if not path.is_file():
        raise unittest.SkipTest(f"{name} is outside the container mount (run with -v to expose it)")
    return path.read_text(encoding="utf-8")


CSP_VALUE = (
    "default-src 'self'; img-src 'self' https: data:; media-src 'self' https: blob:; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
)


# --------------------------------------------------------------------------------------
# DATABASE_URL parsing
# --------------------------------------------------------------------------------------
class DatabaseUrlEdgeCaseTests(SimpleTestCase):
    def test_postgres_and_postgresql_schemes_are_equivalent(self):
        a = database_settings("postgres://u:p@h:5432/db")
        b = database_settings("postgresql://u:p@h:5432/db")
        self.assertEqual(a, b)
        self.assertEqual((a["HOST"], a["PORT"], a["NAME"], a["USER"], a["PASSWORD"]),
                         ("h", "5432", "db", "u", "p"))

    def test_foreign_schemes_and_garbage_are_rejected(self):
        for url in (
            "mysql://u:p@h/db", "postgresql+psycopg://u:p@h/db", "http://u:p@h/db",
            "sqlite:///db.sqlite3", "u:p@h/db", "//u:p@h/db", "   ", "postgresql://u:p@h", "postgresql://u:p@h/",
        ):
            with self.subTest(url=url), self.assertRaises(ImproperlyConfigured):
                database_settings(url)

    def test_missing_port_and_missing_password(self):
        config = database_settings("postgresql://user@db.internal/vocab")
        self.assertEqual(config["PORT"], "")
        self.assertEqual(config["PASSWORD"], "")
        self.assertEqual(config["USER"], "user")
        self.assertEqual(config["OPTIONS"], {})
        params = ConnectionHandler({"default": config})["default"].get_connection_params()
        self.assertNotIn("port", params)
        self.assertNotIn("password", params)

    def test_every_special_character_survives_percent_encoding(self):
        for password in ("p@ss:w/rd?#[]%+ &=", "пароль", "a" * 200, "%41", "%%", "+", " ", ";'\"\\"):
            with self.subTest(password=password):
                url = f"postgresql://{quote('us er@x', safe='')}:{quote(password, safe='')}@h:5/{quote('d b', safe='')}"
                config = database_settings(url)
                self.assertEqual(config["PASSWORD"], password)
                self.assertEqual(config["USER"], "us er@x")
                self.assertEqual(config["NAME"], "d b")
                self.assertEqual((config["HOST"], config["PORT"]), ("h", "5"))

    def test_unencoded_at_sign_in_password_is_taken_from_the_last_at(self):
        config = database_settings("postgresql://u:p@ss@h:5/db")
        self.assertEqual((config["PASSWORD"], config["HOST"]), ("p@ss", "h"))

    def test_query_options_reach_the_driver(self):
        config = database_settings(
            "postgresql://u:p@h:5/db?sslmode=verify-full&sslrootcert=%2Fetc%2Fca.pem&connect_timeout=7&target_session_attrs=read-write"
        )
        params = ConnectionHandler({"default": config})["default"].get_connection_params()
        self.assertEqual(params["sslmode"], "verify-full")
        self.assertEqual(params["sslrootcert"], "/etc/ca.pem")
        self.assertEqual(str(params["connect_timeout"]), "7")
        self.assertEqual(params["host"], "h")
        self.assertEqual(str(params["port"]), "5")

    def test_host_in_query_cannot_override_the_url_host(self):
        config = database_settings("postgresql://u:p@real.host/db?host=evil.host")
        params = ConnectionHandler({"default": config})["default"].get_connection_params()
        self.assertEqual(params["host"], "real.host")

    def test_newlines_and_leading_space_around_url_are_tolerated(self):
        for url in ("postgresql://u:p@h:5/db\n", " postgresql://u:p@h:5/db", "postgresql://u:p@h:5/db\r\n"):
            with self.subTest(url=url):
                config = database_settings(url)
                self.assertEqual((config["NAME"], config["HOST"], config["PASSWORD"]), ("db", "h", "p"))

    def test_trailing_space_in_url_does_not_become_part_of_the_database_name(self):
        # LOW: a variable pasted into the Railway dashboard with a trailing space gives NAME "db ".
        self.assertEqual(database_settings("postgresql://u:p@h:5/db ")["NAME"], "db")

    def test_ipv6_host(self):
        config = database_settings("postgresql://u:p@[::1]:5433/db")
        self.assertEqual((config["HOST"], config["PORT"]), ("::1", "5433"))

    def test_errors_never_echo_the_url_or_the_password(self):
        secret = "S3cr3t-P4ss"
        for url in (
            f"postgresql://u:{secret}@h:notaport/db",
            f"postgresql://u:{secret}@h:5/db#frag",
            f"postgresql://u:{secret}@h:5/",
            f"mysql://u:{secret}@h:5/db",
            f"postgresql://u:{secret}@[::1/db",
            f"postgresql://u:{secret}@h:99999/db",
        ):
            with self.subTest(url=url):
                with self.assertRaises(ImproperlyConfigured) as ctx:
                    database_settings(url)
                self.assertNotIn(secret, str(ctx.exception))
                self.assertNotIn("postgresql://", str(ctx.exception))

    def test_unencoded_slash_in_password_is_not_silently_misparsed(self):
        # LOW: a password that starts with digits and contains an unencoded "/" such as
        # "postgresql://u:5432/ss@host/db" yields HOST="u" PORT=5432 NAME="ss@host/db" with no
        # error (non-numeric prefixes are at least rejected by the port parser).
        try:
            config = database_settings("postgresql://u:5432/ss@host/db")
        except ImproperlyConfigured:
            return
        self.assertNotEqual(config["HOST"], "u", config)
        with self.assertRaises(ImproperlyConfigured):
            database_settings("postgresql://u:pa/ss@host/db")


# --------------------------------------------------------------------------------------
# Production start-up refusals
# --------------------------------------------------------------------------------------
def run_settings(**overrides):
    env = {
        "DJANGO_DEBUG": "0",
        "DJANGO_SECRET_KEY": secrets.token_urlsafe(50),
        "DATABASE_URL": "postgresql://u:p@db.internal:5432/vocab",
        "PRONUNCIATION_PROVIDER": "unconfigured",
        "PRONUNCIATION_SIGNING_SECRET": "",
        "DJANGO_ALLOWED_HOSTS": "vocab.example",
        "DJANGO_CSRF_TRUSTED_ORIGINS": "https://vocab.example",
    }
    env.update({k: v for k, v in overrides.items() if v is not None})
    with patch.dict(os.environ, env):
        for name, value in overrides.items():
            if value is None:
                os.environ.pop(name, None)
        return runpy.run_path(str(BASE_DIR / "config" / "settings.py"))


class ProductionStartupTests(SimpleTestCase):
    def test_baseline_production_settings_load(self):
        loaded = run_settings()
        self.assertFalse(loaded["DEBUG"])
        self.assertTrue(loaded["SECURE_SSL_REDIRECT"])

    def test_missing_secret_key_refuses_to_start(self):
        with self.assertRaises((KeyError, ImproperlyConfigured)):
            run_settings(DJANGO_SECRET_KEY=None)

    def test_missing_database_configuration_refuses_to_start(self):
        with patch.dict(os.environ):
            for name in ("PGDATABASE", "PGUSER", "PGPASSWORD"):
                os.environ.pop(name, None)
            with self.assertRaises((KeyError, ImproperlyConfigured)):
                run_settings(DATABASE_URL=None)

    def test_garbage_database_url_refuses_to_start_without_leaking_it(self):
        with self.assertRaises(ImproperlyConfigured) as ctx:
            run_settings(DATABASE_URL="postgresql://u:Leak-Me-123@h:bad/db")
        self.assertNotIn("Leak-Me-123", str(ctx.exception))

    def test_only_the_literal_one_enables_debug(self):
        for value in ("0", "", "true", "True", "yes", "on", " 1", "1 ", "2"):
            with self.subTest(value=value):
                self.assertFalse(run_settings(DJANGO_DEBUG=value)["DEBUG"])
        self.assertTrue(run_settings(DJANGO_DEBUG="1", PRONUNCIATION_PROVIDER="mock")["DEBUG"])

    def test_mock_pronunciation_and_weak_signing_secret_are_refused(self):
        with self.assertRaises(ImproperlyConfigured):
            run_settings(PRONUNCIATION_PROVIDER="mock")
        for secret in ("x" * 31, "insecure-" + "x" * 40):
            with self.subTest(secret=secret), self.assertRaises(ImproperlyConfigured):
                run_settings(PRONUNCIATION_SIGNING_SECRET=secret)
        run_settings(PRONUNCIATION_SIGNING_SECRET=secrets.token_urlsafe(40))

    def test_weak_secret_key_is_refused_in_production(self):
        # MEDIUM: DJANGO_SECRET_KEY is only read, never validated. "insecure-local-student-port-only"
        # (the compose value, public in the repository) or "x" starts a production process that
        # signs sessions/CSRF tokens with a known key. (The image build uses a throwaway key for
        # collectstatic, so a fix needs an explicit escape hatch for that step.)
        for key in ("", "x", "changeme", "insecure-local-student-port-only", "a" * 20):
            with self.subTest(key=key), self.assertRaises(ImproperlyConfigured):
                run_settings(DJANGO_SECRET_KEY=key)

    def test_production_without_explicit_hosts_does_not_fall_back_to_localhost(self):
        # LOW: with DJANGO_DEBUG=0 and no DJANGO_ALLOWED_HOSTS / DJANGO_CSRF_TRUSTED_ORIGINS the app
        # starts with ["localhost", "127.0.0.1"] and "http://localhost:8010" origins: /healthz is
        # green (it never checks the Host) but every real request is a 400 DisallowedHost.
        with patch.dict(os.environ):
            os.environ.pop("DJANGO_ALLOWED_HOSTS", None)
            os.environ.pop("DJANGO_CSRF_TRUSTED_ORIGINS", None)
            env = {
                "DJANGO_DEBUG": "0", "DJANGO_SECRET_KEY": secrets.token_urlsafe(50),
                "DATABASE_URL": "postgresql://u:p@h/db", "PRONUNCIATION_PROVIDER": "unconfigured",
                "PRONUNCIATION_SIGNING_SECRET": "",
            }
            os.environ.update(env)
            with self.assertRaises(ImproperlyConfigured):
                runpy.run_path(str(BASE_DIR / "config" / "settings.py"))


# --------------------------------------------------------------------------------------
# /healthz
# --------------------------------------------------------------------------------------
def dead_database():
    config = dict(connection.settings_dict)
    config.update(HOST="127.0.0.1", PORT="1", OPTIONS={"connect_timeout": 2})
    return ConnectionHandler({"default": config})["default"]


class HealthcheckSkepticTests(TestCase):
    def test_anonymous_probe_sets_no_cookie_and_no_vary(self):
        response = Client().get("/healthz")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.cookies)
        self.assertNotIn("Set-Cookie", response.headers)
        self.assertNotIn("Vary", response.headers)

    def test_probe_ignores_valid_session_and_csrf_cookies_and_sets_nothing(self):
        client = Client()
        client.get(reverse("login"))
        self.assertIn(settings.CSRF_COOKIE_NAME, client.cookies)
        response = client.get("/healthz")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.cookies)

    def test_probe_with_the_railway_host_header_is_served_over_plain_http(self):
        # Railway probes http://<container>/healthz with Host: healthcheck.railway.app.
        with override_settings(
            ALLOWED_HOSTS=["vocab.example"], SECURE_SSL_REDIRECT=True,
            SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
            SECURE_REDIRECT_EXEMPT=[r"^healthz$"],
        ):
            for query in ("", "?x=1"):
                response = Client().get("/healthz" + query, HTTP_HOST="healthcheck.railway.app")
                self.assertEqual(response.status_code, 200, query)
                self.assertEqual(response.content, b"ok")
            redirected = Client().get("/login/", HTTP_HOST="vocab.example")
            self.assertEqual(redirected.status_code, 301)
            self.assertEqual(Client().get("/", HTTP_HOST="evil.example",
                                          HTTP_X_FORWARDED_PROTO="https").status_code, 400)

    def test_only_get_is_served_and_405_has_no_body_leak(self):
        for method in ("post", "put", "delete", "patch"):
            response = getattr(Client(), method)("/healthz")
            self.assertEqual(response.status_code, 405, method)
            self.assertNotIn(b"ok", response.content)

    def test_head_probe_is_accepted(self):
        # LOW: require_GET answers HEAD with 405 (uptime monitors and some load balancers use HEAD).
        self.assertEqual(Client().head("/healthz").status_code, 200)

    def test_response_is_marked_uncacheable(self):
        # LOW: no Cache-Control at all; a CDN or proxy in front may serve a stale "ok".
        response = Client().get("/healthz")
        directives = response.headers.get("Cache-Control", "")
        self.assertTrue(any(word in directives for word in ("no-store", "no-cache", "max-age=0")), directives)

    def test_real_unreachable_database_gives_503_without_leaking_details(self):
        dead = dead_database()
        try:
            with patch("apps.core.csp.connection", dead):
                response = Client().get("/healthz")
        finally:
            dead.close()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.content, b"unavailable")
        self.assertEqual(response["Content-Type"], "text/plain")
        self.assertFalse(response.cookies)
        text = response.content.decode() + str(dict(response.headers))
        for fragment in ("127.0.0.1", "refused", "connection", "psycopg", "postgres", "Traceback"):
            self.assertNotIn(fragment, text)

    def test_async_probe_against_dead_database_is_503(self):
        dead = dead_database()

        async def run():
            from django.test import AsyncClient
            return await AsyncClient().get("/healthz")

        try:
            with patch("apps.core.csp.connection", dead):
                response = asyncio.run(run())
        finally:
            dead.close()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.content, b"unavailable")

    def test_unexpected_driver_errors_are_never_reported_healthy_and_never_leak(self):
        sentinel = "SENTINEL-host=10.9.8.7-password=hunter2"
        for error in (InterfaceError(sentinel), RuntimeError(sentinel), DatabaseError(sentinel)):
            with self.subTest(error=type(error).__name__):
                with patch("apps.core.csp.connection.cursor", side_effect=error):
                    response = Client(raise_request_exception=False).get("/healthz")
                self.assertGreaterEqual(response.status_code, 500)
                self.assertNotIn(sentinel.encode(), response.content)
                self.assertNotIn("hunter2", str(dict(response.headers)))

    def test_slow_database_is_not_reported_healthy(self):
        # A probe must not turn a cursor timeout into 200.
        with patch("apps.core.csp.connection.cursor", side_effect=TimeoutError("db timeout")):
            response = Client(raise_request_exception=False).get("/healthz")
        self.assertNotEqual(response.status_code, 200)

    def test_probe_runs_exactly_one_query_without_touching_app_tables(self):
        with self.assertNumQueries(1) as captured:
            Client().get("/healthz")
        self.assertEqual(captured.captured_queries[0]["sql"].strip().lower(), "select 1")


# --------------------------------------------------------------------------------------
# CSP: present everywhere, and the app does not need what it forbids
# --------------------------------------------------------------------------------------
class InlineResourceScanner(HTMLParser):
    """Finds everything the production CSP (default-src 'self') would block in a page."""

    JS_TYPES = {None, "", "text/javascript", "application/javascript", "module"}

    def __init__(self):
        super().__init__()
        self.violations = []
        self._in_inline_script = False

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        for name, value in attrs:
            if name == "style":
                self.violations.append(f"<{tag}> style attribute")
            if name.startswith("on"):
                self.violations.append(f"<{tag}> {name}= handler")
            if name in {"href", "src", "action", "formaction", "xlink:href"} and value and \
                    value.strip().lower().startswith("javascript:"):
                self.violations.append(f"<{tag}> javascript: URL")
        if tag == "style":
            self.violations.append("<style> element")
        if tag == "script":
            if attributes.get("src") is None and (attributes.get("type") or "").lower() in self.JS_TYPES:
                self.violations.append("inline <script>")
            elif attributes.get("src", "").startswith(("http:", "https:", "//")):
                self.violations.append(f"external script {attributes['src']}")
        if tag == "link" and attributes.get("rel", "").lower() in {"stylesheet", "preload", "modulepreload"}:
            if attributes.get("href", "").startswith(("http:", "https:", "//")):
                self.violations.append(f"external {attributes['rel']} {attributes['href']}")
        if tag in {"iframe", "object", "embed", "frame"}:
            self.violations.append(f"<{tag}> element")
        if tag == "base":
            self.violations.append("<base> element")
        if tag == "form" and attributes.get("action", "").startswith(("http:", "https:", "//")):
            self.violations.append(f"cross-origin form action {attributes['action']}")
        if tag == "img" and attributes.get("src", "").startswith(("http:", "//")):
            self.violations.append(f"non-https image {attributes['src']}")
        if tag in {"audio", "video", "source"} and attributes.get("src", "").startswith(("http:", "//")):
            self.violations.append(f"non-https media {attributes['src']}")
        if tag == "meta" and (attributes.get("http-equiv") or "").lower() == "refresh":
            self.violations.append("meta refresh")


def scan(html):
    scanner = InlineResourceScanner()
    scanner.feed(html)
    return scanner.violations


def _clear_inherited_tests(cls):
    for name in dir(cls):
        if name.startswith("test_"):
            setattr(cls, name, None)
    return cls


@_clear_inherited_tests
class StaffFixture(test_staff.StaffPagesTests):
    """Reuse the teacher/manager/student/admin fixture without re-running its tests."""

    def assignment_id(self):
        with connection.cursor() as cursor:
            cursor.execute("select id from public.assignments where student_id = %s order by study_day limit 1",
                           [self.student.pk])
            return cursor.fetchone()[0]

    def admin(self):
        return Account.objects.get(username="staff-owner@example.test")

    def pages_by_role(self):
        aid = self.assignment_id()
        return [
            (self.student, [reverse("today"), reverse("study", args=[aid]), reverse("check", args=[aid]),
                            reverse("followup", args=[aid]), reverse("review"), reverse("password")]),
            (self.teacher, [reverse("teacher_groups"), reverse("teacher_group", args=[self.group_id]),
                            reverse("teacher_student", args=[self.group_id, self.student.pk]),
                            reverse("teacher_oral", args=[self.group_id, self.student.pk])]),
            (self.manager, [reverse("manager"), reverse("manager_parents")]),
            (self.admin(), [reverse("admin_groups"), reverse("admin_group_calendar", args=[self.group_id]),
                            reverse("admin_vocabulary"), reverse("admin_review")]),
        ]


class ContentSecurityPolicySkepticTests(StaffFixture):
    def assert_csp(self, response, label):
        values = response.headers.getlist("Content-Security-Policy") if hasattr(response.headers, "getlist") \
            else [response.headers.get("Content-Security-Policy")]
        self.assertEqual(values, [CSP_VALUE], label)

    def test_csp_is_on_every_kind_of_response(self):
        self.login(self.student)
        csrf_client = Client(enforce_csrf_checks=True)
        samples = {
            "login page": self.client.get(reverse("login")),
            "authenticated page": self.client.get(reverse("today")),
            "404": self.client.get("/definitely/not/here/"),
            "405": self.client.post("/healthz"),
            "403 csrf": csrf_client.post(reverse("login"), {"username": "a", "password": "b"}),
            "400 bad host": Client().get("/", HTTP_HOST="evil.example"),
            "anonymous redirect": Client().get("/"),
            "static css": Client().get("/static/app.css"),
            "static js": Client().get("/static/focus.js"),
            "sw.js": Client().get("/sw.js"),
            "manifest": Client().get("/manifest.webmanifest"),
            "openapi json": Client().get("/api/v1/openapi.json"),
            "api 401/404": Client().get("/api/me"),
            "healthz": Client().get("/healthz"),
            "telegram webhook 503/405": Client().get("/api/telegram/webhook"),
        }
        for label, response in samples.items():
            with self.subTest(label):
                self.assert_csp(response, label)

    def test_csp_survives_a_server_error_response(self):
        from apps.accounts.login_view import RateLimitedLoginView
        with patch.object(RateLimitedLoginView, "get", side_effect=RuntimeError("boom")):
            response = Client(raise_request_exception=False).get(reverse("login"))
        self.assertEqual(response.status_code, 500)
        self.assert_csp(response, "500")

    def test_no_rendered_page_needs_inline_script_style_handler_or_foreign_origin(self):
        scanned = 0
        problems = {}
        for account, urls in self.pages_by_role():
            client = Client()
            self.login(account, client)
            for url in urls:
                response = client.get(url, follow=True)
                if response.status_code != 200 or "text/html" not in response["Content-Type"]:
                    continue
                scanned += 1
                found = scan(response.content.decode())
                if found:
                    problems[f"{account.username} {url}"] = found
        anonymous = Client().get(reverse("login"))
        scanned += 1
        if scan(anonymous.content.decode()):
            problems["login"] = scan(anonymous.content.decode())
        self.assertGreaterEqual(scanned, 12, "crawl did not reach enough pages to be meaningful")
        self.assertEqual(problems, {})

    def test_every_template_source_is_free_of_inline_script_style_and_handlers(self):
        problems = {}
        for template in (BASE_DIR / "templates").rglob("*.html"):
            source = re.sub(r"\{%.*?%\}|\{\{.*?\}\}|\{#.*?#\}", "", template.read_text(encoding="utf-8"), flags=re.S)
            found = scan(source)
            if found:
                problems[str(template.relative_to(BASE_DIR))] = found
        self.assertEqual(problems, {})

    def test_static_scripts_do_not_use_constructs_blocked_by_default_src_self(self):
        patterns = {
            "eval": r"\beval\s*\(", "Function ctor": r"\bnew\s+Function\b",
            "string timer": r"set(?:Timeout|Interval)\s*\(\s*['\"`]",
            "style attribute": r"setAttribute\(\s*['\"]style['\"]|\.cssText\b|style\s*=\s*\\?['\"]",
            "inline handler": r"setAttribute\(\s*['\"]on|\.on[a-z]+\s*=\s*['\"`]",
            "javascript: url": r"javascript:", "document.write": r"document\.write",
            "cross-origin fetch": r"fetch\(\s*['\"`]https?:",
            "websocket/eventsource": r"new\s+(?:WebSocket|EventSource)\b",
            "importScripts": r"importScripts\s*\(",
        }
        problems = []
        for script in (BASE_DIR / "static").glob("*.js"):
            text = script.read_text(encoding="utf-8")
            for label, pattern in patterns.items():
                if re.search(pattern, text):
                    problems.append((script.name, label))
        self.assertEqual(problems, [])

    def test_static_stylesheets_load_nothing_from_another_origin(self):
        for stylesheet in (BASE_DIR / "static").glob("*.css"):
            text = stylesheet.read_text(encoding="utf-8")
            with self.subTest(stylesheet.name):
                self.assertNotRegex(text, r"@import|url\(\s*['\"]?(?:https?:)?//")


# --------------------------------------------------------------------------------------
# Static files in the production configuration
# --------------------------------------------------------------------------------------
class StaticFilesProductionTests(SimpleTestCase):
    def test_every_static_reference_in_templates_exists_in_static_dir(self):
        missing = []
        for template in (BASE_DIR / "templates").rglob("*.html"):
            for name in re.findall(r"\{%\s*static\s+['\"]([^'\"]+)['\"]", template.read_text(encoding="utf-8")):
                if not (BASE_DIR / "static" / name).is_file():
                    missing.append((template.name, name))
        self.assertEqual(missing, [])

    def test_collectstatic_manifest_and_whitenoise_serve_hashed_assets(self):
        from django.http import HttpResponse
        from django.test import RequestFactory
        from whitenoise.middleware import WhiteNoiseMiddleware

        with tempfile.TemporaryDirectory() as root:
            storages = {
                "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
                "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
            }
            with override_settings(STATIC_ROOT=root, STORAGES=storages, DEBUG=False,
                                   WHITENOISE_AUTOREFRESH=False, WHITENOISE_USE_FINDERS=False):
                call_command("collectstatic", interactive=False, verbosity=0, stdout=StringIO())
                from django.templatetags.static import static
                hashed = static("app.css")
                self.assertRegex(hashed, r"^/static/app\.[0-9a-f]{12}\.css$")

                middleware = WhiteNoiseMiddleware(lambda request: HttpResponse(status=404))
                factory = RequestFactory()
                response = middleware(factory.get(hashed, HTTP_ACCEPT_ENCODING="gzip"))
                self.assertEqual(response.status_code, 200)
                self.assertIn("immutable", response["Cache-Control"])
                self.assertEqual(response.headers.get("Content-Encoding"), "gzip")

                plain = middleware(factory.get("/static/app.css"))
                self.assertEqual(plain.status_code, 200)
                self.assertNotIn("immutable", plain["Cache-Control"])

                for name in re.findall(r'["\'](/static/[^"\']+)', (BASE_DIR / "static" / "sw.js").read_text()):
                    with self.subTest(sw_asset=name):
                        self.assertEqual(middleware(factory.get(name)).status_code, 200)

                for attack in ("/static/../settings.py", "/static/%2e%2e/%2e%2e/manage.py",
                               "/static/..%2fconfig/settings.py", "/static/staticfiles/../../manage.py"):
                    with self.subTest(attack=attack):
                        self.assertNotEqual(middleware(factory.get(attack)).status_code, 200)

                served = {p.name for p in Path(root).rglob("*") if p.is_file()}
                self.assertFalse({n for n in served if n.endswith((".py", ".html", ".sql", ".env"))})


# --------------------------------------------------------------------------------------
# Security headers on real responses
# --------------------------------------------------------------------------------------
class ProductionHeaderTests(StaffFixture):
    PROD = dict(
        SECURE_SSL_REDIRECT=True, SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
        SECURE_REDIRECT_EXEMPT=[r"^healthz$"], SECURE_HSTS_SECONDS=31536000,
        SECURE_HSTS_INCLUDE_SUBDOMAINS=True, SESSION_COOKIE_SECURE=True, CSRF_COOKIE_SECURE=True,
        ALLOWED_HOSTS=["vocab.example"],
    )

    def test_login_over_https_sets_hardened_cookies_and_headers(self):
        with override_settings(**self.PROD):
            client = Client(HTTP_HOST="vocab.example", HTTP_X_FORWARDED_PROTO="https")
            page = client.get(reverse("login"))
            self.assertEqual(page.status_code, 200)
            self.assertEqual(page["Strict-Transport-Security"], "max-age=31536000; includeSubDomains")
            self.assertEqual(page["X-Content-Type-Options"], "nosniff")
            self.assertEqual(page["X-Frame-Options"], "DENY")
            self.assertIn("Referrer-Policy", page.headers)
            csrf = page.cookies[settings.CSRF_COOKIE_NAME]
            self.assertTrue(csrf["secure"])
            self.assertEqual(csrf["samesite"], "Lax")

            response = client.post(reverse("login"), {"username": self.student.username, "password": self.password})
            self.assertEqual(response.status_code, 302)
            session = response.cookies[settings.SESSION_COOKIE_NAME]
            self.assertTrue(session["secure"])
            self.assertTrue(session["httponly"])
            self.assertEqual(session["samesite"], "Lax")
            self.assertTrue(response.cookies[settings.CSRF_COOKIE_NAME]["secure"])

    def test_http_requests_are_redirected_but_not_with_a_spoofable_host(self):
        with override_settings(**self.PROD):
            response = Client().get("/login/", HTTP_HOST="vocab.example")
            self.assertEqual(response.status_code, 301)
            self.assertEqual(response["Location"], "https://vocab.example/login/")
            # POST to the telegram webhook over http is redirected, not processed.
            post = Client().post("/api/telegram/webhook", "{}", content_type="application/json",
                                 HTTP_HOST="vocab.example")
            self.assertEqual(post.status_code, 301)

    def test_authenticated_pages_are_not_cacheable(self):
        self.login(self.student)
        for url in (reverse("today"), reverse("password")):
            with self.subTest(url=url):
                directives = self.client.get(url)["Cache-Control"]
                self.assertIn("no-store", directives)

    def test_api_v1_and_session_endpoints_do_not_set_permissive_cors(self):
        self.login(self.student)
        for url in ("/api/me", "/api/me/today", reverse("login")):
            response = self.client.get(url, HTTP_ORIGIN="https://evil.example")
            self.assertNotIn("Access-Control-Allow-Origin", response.headers, url)


# --------------------------------------------------------------------------------------
# uvicorn / proxy / rate limit
# --------------------------------------------------------------------------------------
class ProxyAddressTests(StaffFixture):
    def test_uvicorn_default_only_trusts_loopback_forwarded_headers(self):
        from uvicorn.config import Config
        from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

        with patch.dict(os.environ):
            os.environ.pop("FORWARDED_ALLOW_IPS", None)
            trusted = Config("x:y").forwarded_allow_ips
        seen = {}

        async def inner(scope, receive, send):
            seen["client"] = scope["client"]

        middleware = ProxyHeadersMiddleware(inner, trusted_hosts=trusted)
        scope = {"type": "http", "client": ("100.64.0.9", 4444), "scheme": "http",
                 "headers": [(b"x-forwarded-for", b"203.0.113.7"), (b"x-forwarded-proto", b"https")]}
        asyncio.run(middleware(scope, None, None))
        self.assertEqual(seen["client"], ("100.64.0.9", 4444))

    def test_login_ip_bucket_is_the_socket_peer_so_a_shared_proxy_address_locks_everyone(self):
        # Consequence of the previous test: behind Railway the peer is always the proxy.
        proxy = {"REMOTE_ADDR": "100.64.0.9"}
        for index in range(21):
            response = Client().post(
                reverse("login"), {"username": f"nobody{index}@example.test", "password": "wrong"},
                HTTP_X_FORWARDED_FOR=f"203.0.113.{index}", **proxy,
            )
            self.assertEqual(response.status_code, 200)

        def login():
            return Client().post(
                reverse("login"), {"username": self.student.username, "password": self.password},
                HTTP_X_FORWARDED_FOR="198.51.100.200", **proxy,
            ).status_code

        # A class behind one address may mistype more than 20 passwords without locking the others out.
        self.assertEqual(login(), 302)
        with connection.cursor() as cursor:
            for _ in range(200 - 21):
                cursor.execute("select private.register_login_failure('ip:100.64.0.9')")
        self.assertEqual(login(), 429)

    def test_railway_ip_ignores_forwarded_chain_and_invalid_addresses(self):
        from apps.accounts.login_view import login_ip

        meta = {"REMOTE_ADDR": "100.64.0.9", "HTTP_X_REAL_IP": "203.0.113.8",
                "HTTP_X_FORWARDED_FOR": "198.51.100.5"}
        with self.settings(RAILWAY_EDGE=False):
            self.assertEqual(login_ip(meta), "100.64.0.9")
        with self.settings(RAILWAY_EDGE=True):
            self.assertEqual(login_ip(meta), "203.0.113.8")
            meta["HTTP_X_REAL_IP"] = "invalid, 192.0.2.1"
            self.assertEqual(login_ip(meta), "100.64.0.9")

    def test_start_command_disables_forwarded_chain(self):
        sources = "\n".join([
            (DEPLOY_DIR / "start-web.sh").read_text(encoding="utf-8"),
            (REPO_ROOT / "Dockerfile.railway").read_text(encoding="utf-8")
            if (REPO_ROOT / "Dockerfile.railway").is_file() else "",  # not mounted in compose
            (DEPLOY_DIR / "railway.web.json").read_text(encoding="utf-8"),
        ])
        self.assertIn("--no-proxy-headers", sources)


# --------------------------------------------------------------------------------------
# provision_db_roles / vocab_app privileges
# --------------------------------------------------------------------------------------
TABLE_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
ALLOWED_TABLE_PRIVILEGES = {
    "public.django_session": {"SELECT", "INSERT", "UPDATE", "DELETE"},
    "public.student_port_account": {"SELECT", "UPDATE"},
    "auth.sessions": {"SELECT", "INSERT", "DELETE"},
}
ALLOWED_COLUMN_SELECT_ONLY = {"public.profiles": {"id", "active"}, "public.user_roles": {"user_id", "role"}}
ALLOWED_FUNCTIONS = {
    "auth.jwt", "auth.role", "auth.uid", "private.login_blocked", "private.register_login_failure",
    "private.manage_student",
    "private.manage_staff",
    "private.reset_enrollment_date",
}


class AppRoleSkepticTests(StaffFixture):
    def setUp(self):
        super().setUp()
        self.password_value = secrets.token_urlsafe(24)
        provision(self.password_value)

    def as_app(self):
        with connection.cursor() as cursor:
            cursor.execute(f"set local session authorization {ROLE}")
        self.addCleanup(self._back_to_owner)

    @staticmethod
    def _back_to_owner():
        try:
            with connection.cursor() as cursor:
                cursor.execute("reset session authorization")
        except DatabaseError:
            pass

    def denied(self, sql, params=None):
        with self.assertRaises(ProgrammingError, msg=sql), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(sql, params)

    def test_privilege_matrix_is_exactly_what_the_grants_file_promises(self):
        extra = []
        with connection.cursor() as cursor:
            cursor.execute(
                "select n.nspname || '.' || c.relname, c.oid, c.relkind from pg_class c "
                "join pg_namespace n on n.oid = c.relnamespace "
                "where n.nspname in ('public', 'auth', 'private') and c.relkind in ('r','p','v','m','f','S')"
            )
            for name, oid, kind in cursor.fetchall():
                if kind == "S":
                    for privilege in ("USAGE", "SELECT", "UPDATE"):
                        cursor.execute("select has_sequence_privilege(%s, %s, %s)", [ROLE, oid, privilege])
                        if cursor.fetchone()[0]:
                            extra.append((name, privilege))
                    continue
                for privilege in TABLE_PRIVILEGES:
                    cursor.execute("select has_table_privilege(%s, %s, %s)", [ROLE, oid, privilege])
                    if cursor.fetchone()[0] and privilege not in ALLOWED_TABLE_PRIVILEGES.get(name, set()):
                        extra.append((name, privilege))
                cursor.execute(
                    "select a.attname from pg_attribute a where a.attrelid = %s and a.attnum > 0 "
                    "and not a.attisdropped and (has_column_privilege(%s, a.attrelid, a.attnum, 'SELECT') "
                    "or has_column_privilege(%s, a.attrelid, a.attnum, 'INSERT') "
                    "or has_column_privilege(%s, a.attrelid, a.attnum, 'UPDATE') "
                    "or has_column_privilege(%s, a.attrelid, a.attnum, 'REFERENCES'))",
                    [oid, ROLE, ROLE, ROLE, ROLE],
                )
                columns = {row[0] for row in cursor.fetchall()}
                if name in ALLOWED_TABLE_PRIVILEGES:
                    continue
                if columns != ALLOWED_COLUMN_SELECT_ONLY.get(name, set()):
                    extra.append((name, "columns", sorted(columns)))
        self.assertEqual(extra, [])

    def test_only_the_expected_functions_are_executable_and_no_security_definer_leaks(self):
        with connection.cursor() as cursor:
            cursor.execute(
                "select n.nspname || '.' || p.proname, p.prosecdef from pg_proc p "
                "join pg_namespace n on n.oid = p.pronamespace "
                "where n.nspname in ('public', 'auth', 'private') "
                "and has_function_privilege(%s, p.oid, 'EXECUTE')", [ROLE],
            )
            executable = {name: definer for name, definer in cursor.fetchall()}
        self.assertEqual(set(executable) - ALLOWED_FUNCTIONS, set())

    def test_no_schema_database_or_object_creation_rights(self):
        with connection.cursor() as cursor:
            for schema in ("public", "auth", "private"):
                cursor.execute("select has_schema_privilege(%s, %s, 'CREATE')", [ROLE, schema])
                self.assertFalse(cursor.fetchone()[0], schema)
            cursor.execute("select has_database_privilege(%s, current_database(), 'CREATE')", [ROLE])
            self.assertFalse(cursor.fetchone()[0])
            cursor.execute("select rolsuper or rolcreaterole or rolcreatedb or rolbypassrls or rolreplication "
                           "from pg_roles where rolname = %s", [ROLE])
            self.assertFalse(cursor.fetchone()[0])
            cursor.execute("select count(*) from pg_roles where rolname = %s and rolvaliduntil is not null", [ROLE])
            self.assertEqual(cursor.fetchone()[0], 0, "role password must not expire")
        self.as_app()
        for sql in ("create table public.pwn (id int)", "create schema pwn", "create function public.f() returns int "
                    "language sql as 'select 1'", "create role pwn", "alter role vocab_app superuser",
                    "grant all on public.profiles to vocab_app"):
            self.denied(sql)

    def test_app_role_cannot_read_secrets_identities_or_other_students_data_as_itself(self):
        self.as_app()
        for sql in (
            "select * from private.app_secrets", "select * from private.login_attempts", "select email from auth.users",
            "select display_name from public.profiles", "select * from public.profiles",
            "select * from public.assignments", "select * from public.session_answer_events",
            "select * from public.review_sessions", "select * from public.guardian_links",
            "select * from public.django_migrations", "select * from public.student_port_account_groups",
            "update public.profiles set active = false", "update public.user_roles set role = 'admin'",
            "insert into public.user_roles (user_id, role) values (gen_random_uuid(), 'admin')",
            "delete from public.enrollments", "update public.session_answer_events set id = id",
            "update auth.sessions set user_id = user_id", "truncate public.django_session",
            "delete from public.student_port_account", "insert into public.student_port_account (id) values (gen_random_uuid())",
        ):
            with self.subTest(sql=sql):
                self.denied(sql)

    def test_app_role_cannot_assume_owner_superuser_or_unrelated_roles(self):
        with connection.cursor() as cursor:
            cursor.execute(
                "select rolname from pg_roles where rolname !~ '^pg_' and rolname not in "
                "('anon', 'authenticated', 'service_role', %s)", [ROLE],
            )
            others = [name for (name,) in cursor.fetchall()]
        self.assertIn("vocab", others)
        self.as_app()
        for name in others:
            with self.subTest(role=name):
                self.denied(f'set local role "{name}"')

    def test_service_role_membership_still_cannot_read_app_secrets_directly(self):
        # Design: the web role may `set local role service_role` (BYPASSRLS) for service_rpc_sync.
        # Table privileges still have to keep the signing secret out of reach.
        with connection.cursor() as cursor:
            cursor.execute(
                "insert into private.app_secrets (name, value) values ('skeptic_probe', %s) on conflict do nothing",
                ["x" * 48])
        self.as_app()
        with connection.cursor() as cursor:
            cursor.execute("set local role service_role")
        for sql in ("select value from private.app_secrets", "select * from auth.users",
                    "select * from private.login_attempts"):
            with self.subTest(sql=sql):
                self.denied(sql)

    def test_rls_still_isolates_students_when_the_session_user_is_the_app_role(self):
        session_id = uuid.uuid4()
        with connection.cursor() as cursor:
            cursor.execute("insert into auth.sessions (id, user_id, created_at, not_after) values "
                           "(%s, %s, now(), now() + interval '1 day')", [session_id, self.student.pk])
        self.as_app()
        claims = json.dumps({"sub": str(self.student.pk), "session_id": str(session_id), "role": "authenticated"})
        with connection.cursor() as cursor:
            cursor.execute("set local role authenticated")
            # No identity claims: nothing is visible at all.
            cursor.execute("select count(*) from public.enrollments")
            self.assertEqual(cursor.fetchone()[0], 0)
            cursor.execute("select set_config('request.jwt.claims', %s, true)", [claims])
            cursor.execute("select count(*) from public.enrollments where student_id = %s", [self.student.pk])
            self.assertEqual(cursor.fetchone()[0], 1)
            for table, column in (("enrollments", "student_id"), ("profiles", "id"), ("user_roles", "user_id")):
                cursor.execute(f"select count(*) from public.{table} where {column} = %s", [self.other.pk])
                self.assertEqual(cursor.fetchone()[0], 0, table)
            cursor.execute("select count(*) from public.groups where id = %s", [self.other_group_id])
            self.assertEqual(cursor.fetchone()[0], 0)
        for sql, params in (
            ("update public.profiles set display_name = 'pwned' where id = %s", [self.other.pk]),
            ("update public.profiles set active = false where id = %s", [self.student.pk]),
            ("delete from public.enrollments where student_id = %s", [self.other.pk]),
            ("insert into public.user_roles (user_id, role) values (%s, 'admin')", [self.student.pk]),
            ("update public.user_roles set role = 'admin' where user_id = %s", [self.student.pk]),
            ("select * from private.app_secrets", None),
            ("select * from public.assignments", None),
        ):
            with self.subTest(sql=sql):
                self.denied(sql, params)
        with connection.cursor() as cursor:
            cursor.execute("reset role")
            cursor.execute("select current_user, session_user")
            self.assertEqual(cursor.fetchone(), (ROLE, ROLE))
        self._back_to_owner()
        with connection.cursor() as cursor:
            cursor.execute("select count(*) from public.user_roles where user_id = %s and role = 'admin'",
                           [self.student.pk])
            self.assertEqual(cursor.fetchone()[0], 0)

    def test_every_page_and_flow_works_when_the_web_process_runs_as_the_app_role(self):
        pages = self.pages_by_role()
        self.as_app()
        failures = []
        for account, urls in pages:
            client = Client(raise_request_exception=False)
            if not client.login(username=account.username, password=self.password):
                failures.append(("login", account.username))
                continue
            for url in urls:
                response = client.get(url)
                if response.status_code >= 500:
                    failures.append((account.username, url, response.status_code))
            api = client.get("/api/me")
            if api.status_code != 200:
                failures.append((account.username, "/api/me", api.status_code))
            client.post(reverse("logout"))
        self.assertEqual(failures, [])

    def test_password_change_and_logout_work_as_the_app_role(self):
        self.as_app()
        client = Client(raise_request_exception=False)
        self.assertTrue(client.login(username=self.student.username, password=self.password))
        second = Client()
        self.assertTrue(second.login(username=self.student.username, password=self.password))
        new_password = secrets.token_urlsafe(18)
        response = client.post(reverse("password"), {
            "old_password": self.password, "new_password1": new_password, "new_password2": new_password,
        })
        self.assertEqual(response.status_code, 302, getattr(response, "content", b"")[:300])
        self.assertEqual(second.get(reverse("today")).status_code, 302)
        self.assertEqual(client.get(reverse("today")).status_code, 200)
        client.post(reverse("logout"))
        self.assertEqual(client.get(reverse("today")).status_code, 302)
        self.assertTrue(Client().login(username=self.student.username, password=new_password))

    def test_telegram_digest_and_webhook_work_as_the_app_role(self):
        self.as_app()
        out = StringIO()
        call_command("send_telegram_digest", stdout=out)
        self.assertIn("disabled", out.getvalue())
        with override_settings(TELEGRAM_NOTIFICATIONS_ENABLED="true", TELEGRAM_BOT_TOKEN="123:test-token"):
            out = StringIO()
            call_command("send_telegram_digest", stdout=out)
            self.assertIn("processed=", out.getvalue())
        with override_settings(TELEGRAM_WEBHOOK_SECRET="w" * 40):
            response = Client().post(
                "/api/telegram/webhook",
                json.dumps({"message": {"text": "/start ABCDEF", "chat": {"id": 5, "type": "private"}}}),
                content_type="application/json", HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN="w" * 40,
            )
        self.assertIn(response.status_code, {200}, response.content[:200])

    def test_app_role_cannot_run_owner_only_commands(self):
        self.as_app()
        with override_settings(PRONUNCIATION_SIGNING_SECRET="s" * 40):
            with self.assertRaises(Exception):
                with transaction.atomic():
                    call_command("sync_app_secrets", stdout=StringIO())
        with patch.dict(os.environ, {"APP_DB_PASSWORD": secrets.token_urlsafe(24)}):
            with self.assertRaises(Exception):
                with transaction.atomic():
                    call_command("provision_db_roles", stdout=StringIO(), stderr=StringIO())


class ProvisionSkepticTests(TestCase):
    def grants_file(self, text):
        directory = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(directory, ignore_errors=True))
        path = directory / "grants.sql"
        path.write_text(text, encoding="utf-8")
        return path

    def test_password_with_quotes_and_unicode_is_stored_verbatim(self):
        from .test_provision import role_row, scram_matches
        for password in ("it's-a-\"quoted\"-pass-\\-%s-$$-ok", "пароль-пароль-пароль-123", "p" * 300):
            with self.subTest(password=password[:12]):
                provision(password)
                self.assertTrue(scram_matches(role_row()[-1], password))

    def test_password_length_boundary(self):
        for password in ("", " ", "a" * 15):
            with self.subTest(length=len(password)), patch.dict(os.environ, {"APP_DB_PASSWORD": password}):
                with self.assertRaises(Exception):
                    call_command("provision_db_roles", stdout=StringIO())
        provision("a" * 16)

    def test_unset_password_variable_fails_cleanly(self):
        with patch.dict(os.environ):
            os.environ.pop("APP_DB_PASSWORD", None)
            with self.assertRaises(Exception) as ctx:
                call_command("provision_db_roles", stdout=StringIO())
        self.assertIn("APP_DB_PASSWORD", str(ctx.exception))

    def test_failure_output_does_not_contain_password_or_sql(self):
        password = "Fail-Pass-" + secrets.token_hex(12)
        with patch.dict(os.environ, {"APP_DB_PASSWORD": password}), \
                patch("apps.core.management.commands.provision_db_roles.GRANTS_FILE",
                      self.grants_file("grant select on public.no_such_table to vocab_app;")):
            with self.assertRaises(Exception) as ctx:
                call_command("provision_db_roles", stdout=StringIO(), stderr=StringIO())
        self.assertNotIn(password, str(ctx.exception))
        self.assertNotIn("grant select", str(ctx.exception))
        self.assertNotIn(password, repr(ctx.exception.__cause__))
        self.assertIsNone(ctx.exception.__cause__)

    def test_failed_provision_rolls_back_role_changes(self):
        provision("a" * 20)
        with connection.cursor() as cursor:
            cursor.execute("alter role vocab_app createdb")
        broken = "alter role vocab_app nocreatedb; select 1/0;"
        with patch.dict(os.environ, {"APP_DB_PASSWORD": "b" * 20}), \
                patch("apps.core.management.commands.provision_db_roles.GRANTS_FILE", self.grants_file(broken)):
            with self.assertRaises(Exception):
                call_command("provision_db_roles", stdout=StringIO(), stderr=StringIO())
        with connection.cursor() as cursor:
            cursor.execute("select rolcreatedb from pg_roles where rolname = 'vocab_app'")
            self.assertTrue(cursor.fetchone()[0], "partial failure must not half-apply")

    def test_grants_file_is_rerunnable_after_manual_extra_grants(self):
        provision("a" * 20)
        with connection.cursor() as cursor:
            cursor.execute("grant select on public.assignments to vocab_app")
            cursor.execute("grant select (display_name) on public.profiles to vocab_app")
            cursor.execute("grant execute on function private.issue_assignments(uuid, date) to vocab_app")
        provision("a" * 20)
        with connection.cursor() as cursor:
            cursor.execute("select has_table_privilege('vocab_app', 'public.assignments', 'select'), "
                           "has_column_privilege('vocab_app', 'public.profiles', 'display_name', 'select')")
            self.assertEqual(cursor.fetchone(), (False, False))
            cursor.execute("select count(*) from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
                           "where n.nspname = 'private' and p.proname = 'issue_assignments' "
                           "and has_function_privilege('vocab_app', p.oid, 'execute')")
            self.assertEqual(cursor.fetchone()[0], 0)

    def test_policies_for_app_role_are_select_only_and_scoped_to_it(self):
        provision("a" * 20)
        with connection.cursor() as cursor:
            cursor.execute("select tablename, cmd, roles::text from pg_policies where policyname = 'vocab_app_read' "
                           "order by tablename")
            self.assertEqual(cursor.fetchall(), [("profiles", "SELECT", "{vocab_app}"), ("user_roles", "SELECT", "{vocab_app}")])

    def test_provision_survives_concurrent_style_double_run_in_one_transaction(self):
        provision("a" * 20)
        provision("b" * 20)
        provision("c" * 20)
        with connection.cursor() as cursor:
            cursor.execute("select count(*) from pg_policies where policyname = 'vocab_app_read'")
            self.assertEqual(cursor.fetchone()[0], 2)


class CreateAdminSkepticTests(TestCase):
    email = "skeptic.admin@example.test"

    def run_command(self, password, email=None, name="Admin", extra_env=None):
        out = StringIO()
        env = {"CREATE_ADMIN_PASSWORD": password, **(extra_env or {})}
        with patch.dict(os.environ, env):
            call_command("create_admin", email or self.email, name, stdout=out, stderr=out)
        return out.getvalue()

    def count(self, email=None):
        email = (email or self.email).lower()
        with connection.cursor() as cursor:
            cursor.execute("select count(*) from auth.users where lower(email) = %s", [email])
            users = cursor.fetchone()[0]
            cursor.execute("select count(*) from public.user_roles r join auth.users u on u.id = r.user_id "
                           "where lower(u.email) = %s and r.role = 'admin'", [email])
            roles = cursor.fetchone()[0]
        return users, roles, Account.objects.filter(username=email).count()

    def test_email_case_and_whitespace_do_not_create_duplicates(self):
        password = secrets.token_urlsafe(24)
        self.run_command(password)
        self.run_command(password, email="  Skeptic.Admin@Example.TEST ")
        self.assertEqual(self.count(), (1, 1, 1))

    def test_password_equal_to_email_or_common_or_numeric_is_rejected(self):
        for weak in (self.email, "password", "12345678", "qwertyuiop", "Admin", "skeptic.admin"):
            with self.subTest(weak=weak), self.assertRaises(Exception):
                self.run_command(weak)
        self.assertEqual(self.count(), (0, 0, 0))

    def test_failure_paths_do_not_echo_the_password(self):
        password = "12345678"
        with self.assertRaises(Exception) as ctx:
            self.run_command(password)
        self.assertNotIn(password, str(ctx.exception))
        secret = secrets.token_urlsafe(24)
        with self.assertRaises(Exception) as ctx:
            self.run_command(secret, email="not-an-email")
        self.assertNotIn(secret, str(ctx.exception))

    def test_hash_and_password_never_appear_in_output_or_database_plaintext(self):
        password = secrets.token_urlsafe(24)
        output = self.run_command(password)
        self.assertNotIn(password, output)
        account = Account.objects.get(username=self.email)
        self.assertNotIn(password, account.password)
        self.assertTrue(account.password.startswith(("pbkdf2_sha256$", "bcrypt$")))
        with connection.cursor() as cursor:
            cursor.execute("select encrypted_password from auth.users where email = %s", [self.email])
            stored = cursor.fetchone()[0]
        self.assertFalse(stored and password in stored)

    def test_demotion_safe_rerun_keeps_other_roles_and_reactivates_profile(self):
        password = secrets.token_urlsafe(24)
        self.run_command(password)
        user_id = Account.objects.get(username=self.email).pk
        with connection.cursor() as cursor:
            cursor.execute("update public.profiles set active = false where id = %s", [user_id])
            cursor.execute("insert into public.user_roles (user_id, role) values (%s, 'teacher')", [user_id])
        Account.objects.filter(pk=user_id).update(is_active=False)
        self.run_command(secrets.token_urlsafe(24))
        with connection.cursor() as cursor:
            cursor.execute("select active from public.profiles where id = %s", [user_id])
            self.assertTrue(cursor.fetchone()[0])
            cursor.execute("select count(*) from public.user_roles where user_id = %s", [user_id])
            self.assertEqual(cursor.fetchone()[0], 2)
        self.assertTrue(Account.objects.get(pk=user_id).is_active)

    def test_existing_auth_user_without_django_account_is_adopted_not_duplicated(self):
        user_id = uuid.uuid4()
        with connection.cursor() as cursor:
            cursor.execute("insert into auth.users (id, email) values (%s, %s)", [user_id, self.email.upper()])
        self.run_command(secrets.token_urlsafe(24))
        self.assertEqual(Account.objects.get(username=self.email).pk, user_id)
        self.assertEqual(self.count(), (1, 1, 1))

    def test_prompt_mode_requires_matching_confirmation(self):
        env = {"CREATE_ADMIN_PASSWORD": ""}
        with patch.dict(os.environ, env), patch("apps.core.management.commands.create_admin.getpass",
                                                side_effect=[secrets.token_urlsafe(20), "different"]):
            with self.assertRaises(Exception):
                call_command("create_admin", self.email, "Admin", stdout=StringIO())
        self.assertEqual(self.count(), (0, 0, 0))

    def test_very_long_and_unicode_names_and_emails(self):
        with self.assertRaises(Exception):
            self.run_command(secrets.token_urlsafe(24), email="a" * 300 + "@example.test")
        with self.assertRaises(Exception):
            self.run_command(secrets.token_urlsafe(24), name="   ")
        self.run_command(secrets.token_urlsafe(24), name="Администратор Ёлкин ☃")
        self.assertEqual(self.count(), (1, 1, 1))


# --------------------------------------------------------------------------------------
# Shell scripts, exercised with fake external programs
# --------------------------------------------------------------------------------------
def write_executable(directory, name, body):
    path = Path(directory) / name
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8", newline="\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


SECRET_OWNER_URL = "postgresql://owner:OWNER-SECRET-pw@db.internal:5432/railway"
SECRET_APP_PASSWORD = "APP-SECRET-password-123456"
SECRET_APP_URL = f"postgresql://vocab_app:{SECRET_APP_PASSWORD}@db.internal:5432/railway"


@unittest.skipUnless(Path("/app").is_dir() and Path("/bin/sh").exists(), "needs the /app container layout")
class StartWebScriptTests(SimpleTestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.log = self.tmp / "calls.log"
        self.envlog = self.tmp / "uvicorn.env"
        write_executable(self.tmp, "python", (
            'echo "python $* | DATABASE_URL=${DATABASE_URL-unset} | OWNER=${OWNER_DATABASE_URL-unset}" >> "$LOG"\n'
            'if [ -n "${FAIL_ON:-}" ]; then case "$*" in *"$FAIL_ON"*) exit 7;; esac; fi\nexit 0\n'))
        write_executable(self.tmp, "uvicorn", 'echo "uvicorn $*" >> "$LOG"\nenv > "$ENVLOG"\nexit 0\n')

    def run_script(self, **overrides):
        env = {
            "PATH": f"{self.tmp}:{os.environ['PATH']}", "LOG": str(self.log), "ENVLOG": str(self.envlog),
            "OWNER_DATABASE_URL": SECRET_OWNER_URL, "DATABASE_URL": SECRET_APP_URL,
            "APP_DB_PASSWORD": SECRET_APP_PASSWORD, "PORT": "8123", "DJANGO_SECRET_KEY": "k" * 50,
        }
        env.update({k: v for k, v in overrides.items() if v is not None})
        for name, value in overrides.items():
            if value is None:
                env.pop(name, None)
        return subprocess.run(["sh", str(DEPLOY_DIR / "start-web.sh")], env=env, capture_output=True, text=True,
                              timeout=60)

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_runs_owner_steps_then_execs_web_without_owner_credentials(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls()
        self.assertEqual([c.split(" | ")[0] for c in calls[:3]], [
            "python manage.py migrate --noinput", "python manage.py provision_db_roles",
            "python manage.py sync_app_secrets"])
        for call in calls[:3]:
            self.assertIn(f"DATABASE_URL={SECRET_OWNER_URL}", call)
        self.assertTrue(calls[3].startswith("uvicorn config.asgi:application --host 0.0.0.0 --port 8123"))
        environment = self.envlog.read_text()
        self.assertNotIn("OWNER_DATABASE_URL", environment)
        self.assertNotIn("APP_DB_PASSWORD", environment)
        self.assertNotIn("OWNER-SECRET", environment)
        self.assertIn(f"DATABASE_URL={SECRET_APP_URL}", environment)
        self.assertIn("DJANGO_SECRET_KEY=", environment)
        self.assertNotIn("OWNER-SECRET", calls[3] + result.stdout + result.stderr)
        self.assertNotIn(SECRET_APP_PASSWORD, calls[3] + result.stdout + result.stderr)
        for call in calls[:3]:
            self.assertNotIn("OWNER-SECRET", call.split(" | ")[0], "secrets must not be on argv")

    def test_each_owner_step_failure_stops_before_the_web_server(self):
        for failing in ("migrate", "provision_db_roles", "sync_app_secrets"):
            with self.subTest(failing=failing):
                self.log.unlink(missing_ok=True)
                result = self.run_script(FAIL_ON=failing)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(any(c.startswith("uvicorn") for c in self.calls()))

    def test_every_required_variable_is_enforced_before_any_step_runs(self):
        for name in ("OWNER_DATABASE_URL", "DATABASE_URL", "APP_DB_PASSWORD", "PORT"):
            with self.subTest(name=name):
                self.log.unlink(missing_ok=True)
                result = self.run_script(**{name: None})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(name, result.stderr)
                self.assertEqual(self.calls(), [])
                self.assertNotIn("OWNER-SECRET", result.stderr)

    def test_empty_required_variable_is_rejected_too(self):
        for name in ("OWNER_DATABASE_URL", "DATABASE_URL", "APP_DB_PASSWORD", "PORT"):
            with self.subTest(name=name):
                self.assertNotEqual(self.run_script(**{name: ""}).returncode, 0)

    def test_web_concurrency_is_passed_as_a_single_argument(self):
        self.assertEqual(self.run_script(WEB_CONCURRENCY="3").returncode, 0)
        self.assertIn("--workers 3 --no-access-log", self.calls()[-1])
        self.log.unlink()
        self.run_script()
        self.assertIn("--workers 2 --no-access-log", self.calls()[-1])

    def test_port_with_shell_metacharacters_is_not_interpreted(self):
        marker = self.tmp / "pwned"
        self.run_script(PORT=f"8000; touch {marker}")
        self.assertFalse(marker.exists())

    def test_web_process_is_refused_when_database_url_is_the_owner_url(self):
        # LOW/MEDIUM: nothing checks that DATABASE_URL really is the least-privilege role; pointing it
        # at the owner (the default Railway Postgres variable) silently runs the public web process
        # as the schema owner and defeats the whole vocab_app design.
        result = self.run_script(DATABASE_URL=SECRET_OWNER_URL)
        self.assertNotEqual(result.returncode, 0)

    def test_database_url_password_must_match_app_db_password(self):
        # LOW: provision_db_roles sets the role password to APP_DB_PASSWORD on every start; if
        # DATABASE_URL carries a different password the new release cannot connect, /healthz fails
        # and, since the role password was already rotated, the previous release breaks too.
        result = self.run_script(DATABASE_URL="postgresql://vocab_app:another-password-0000@db.internal/railway")
        self.assertNotEqual(result.returncode, 0)


@unittest.skipUnless(Path("/bin/bash").exists() or Path("/usr/bin/bash").exists(), "needs bash")
class BackupScriptTests(SimpleTestCase):
    DUMP = b"PGDMP\x01\x0e-fake-custom-format-dump-" + os.urandom(64)

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.work = self.tmp / "tmp"
        self.work.mkdir()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.dump_file = self.tmp / "dump.bin"
        self.dump_file.write_bytes(self.DUMP)
        # Keep libpq URL parsing real, replace only the external database.
        (self.bin / "sitecustomize.py").write_text("""
import os
import psycopg

class Snapshot:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def execute(self, sql):
        self.sql = sql
        if os.getenv('FAIL_SNAPSHOT'):
            raise psycopg.DatabaseError('private diagnostic')
        return self

    def fetchone(self):
        if 'pg_export_snapshot' in self.sql:
            return ('0001-0002-1',)
        return ({'counts': {'public.profiles': 7}, 'migrations': ['student_port.0001_initial']},)

psycopg.connect = lambda *args, **kwargs: Snapshot()
""")
        write_executable(self.bin, "pg_dump", (
            'echo "$*" > "$TESTDIR/pg_dump.argv"\nenv | grep -E "^(PG|BACKUP)" | sort > "$TESTDIR/pg_dump.env"\n'
            'cat "$DUMP_FILE"\nexit "${PGDUMP_RC:-0}"\n'))
        write_executable(self.bin, "curl", (
            'echo "$*" > "$TESTDIR/curl.argv"\ncat > "$TESTDIR/curl.stdin"\n'
            'prev=""; for a in "$@"; do if [ "$prev" = "--upload-file" ]; then cp "$a" "$TESTDIR/uploaded"; fi; prev="$a"; done\n'
            'exit "${CURL_RC:-0}"\n'))
        self.base_env = {
            "PATH": f"{self.bin}:{os.environ['PATH']}", "TESTDIR": str(self.tmp), "TMPDIR": str(self.work),
            "DUMP_FILE": str(self.dump_file),
            "PYTHONPATH": str(self.bin),
            "BACKUP_DATABASE_URL": "postgresql://backup_user:" + quote("D@ta/B:ase%Pw", safe="") + "@db.internal:5432/railway?sslmode=require",
            "BACKUP_PASSPHRASE": "pass phrase with spaces -and-dash",
            "BACKUP_S3_ENDPOINT": "https://s3.eu-west.example.test/", "BACKUP_S3_BUCKET": "vocab-backups",
            "BACKUP_S3_REGION": "eu-west", "BACKUP_S3_ACCESS_KEY_ID": "AKIAEXAMPLEKEYID",
            "BACKUP_S3_SECRET_ACCESS_KEY": 'sEcReT/key+with"quote\\and-bs',
        }

    def run_script(self, **overrides):
        env = dict(self.base_env)
        for name, value in overrides.items():
            if value is None:
                env.pop(name, None)
            else:
                env[name] = value
        return subprocess.run(["bash", str(DEPLOY_DIR / "backup.sh")], env=env, capture_output=True, text=True,
                              timeout=120)

    def read(self, name):
        return (self.tmp / name).read_text()

    def test_success_uploads_an_encrypted_gzip_of_the_dump_and_leaks_nothing(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("uploaded", result.stdout)
        uploaded = (self.tmp / "uploaded").read_bytes()
        self.assertNotIn(self.DUMP, uploaded)
        self.assertTrue(uploaded.startswith(b"Salted__"))
        plain = subprocess.run(
            ["sh", "-c", "openssl enc -d -aes-256-cbc -pbkdf2 -pass env:PP | gunzip -c"],
            input=uploaded, capture_output=True, env={**os.environ, "PP": self.base_env["BACKUP_PASSPHRASE"]},
        )
        self.assertEqual(plain.stdout, self.DUMP)
        everything = result.stdout + result.stderr + self.read("curl.argv") + self.read("pg_dump.argv")
        for secret in ("sEcReT", "AKIAEXAMPLEKEYID", "pass phrase", "D@ta", "D%40ta", "Pw"):
            self.assertNotIn(secret, everything, secret)
        self.assertEqual(self.read("pg_dump.argv").split(), ["-w", "-Fc", "--snapshot=0001-0002-1"])
        self.assertIn("-v1.", self.read("curl.argv"))
        packed = subprocess.run(
            ["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-pass", "env:PP"],
            input=uploaded, capture_output=True, env={**os.environ, "PP": self.base_env["BACKUP_PASSPHRASE"]},
            check=True,
        ).stdout
        self.assertEqual(json.loads(packed[10:].split(b"\0", 1)[0])["counts"], {"public.profiles": 7})
        self.assertEqual(list(self.work.iterdir()), [], "temporary archive must be removed")

    def test_failed_snapshot_is_never_uploaded(self):
        result = self.run_script(FAIL_SNAPSHOT="yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("private diagnostic", result.stderr)
        self.assertFalse((self.tmp / "curl.argv").exists())

    def test_credentials_travel_only_through_curl_stdin_and_are_quoted(self):
        self.assertEqual(self.run_script().returncode, 0)
        config = self.read("curl.stdin")
        self.assertIn('user = "AKIAEXAMPLEKEYID:sEcReT/key+with\\"quote\\\\and-bs"', config)
        argv = self.read("curl.argv")
        self.assertIn("--proto =https", argv)
        self.assertIn("--aws-sigv4 aws:amz:eu-west:s3", argv)
        self.assertRegex(argv, r"--url https://s3\.eu-west\.example\.test/vocab-backups/vocab-\d{8}T\d{6}Z-[A-Za-z0-9.]+\.dump\.gz\.enc")
        self.assertNotIn("//vocab-backups", argv)

    def test_database_credentials_are_decoded_into_libpq_environment_only(self):
        self.assertEqual(self.run_script().returncode, 0)
        environment = self.read("pg_dump.env")
        self.assertIn("PGPASSWORD=D@ta/B:ase%Pw", environment)
        self.assertIn("PGUSER=backup_user", environment)
        self.assertIn("PGSSLMODE=require", environment)
        self.assertNotIn("BACKUP_PASSPHRASE", environment)
        self.assertNotIn("BACKUP_DATABASE_URL", environment)
        self.assertNotIn("BACKUP_S3_SECRET_ACCESS_KEY", environment)

    def test_failed_pg_dump_is_never_uploaded_even_with_partial_output(self):
        for rc in ("1", "2", "141"):
            with self.subTest(rc=rc):
                for leftover in self.tmp.glob("curl.*"):
                    leftover.unlink()
                result = self.run_script(PGDUMP_RC=rc)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("failed", result.stderr)
                self.assertFalse((self.tmp / "curl.argv").exists(), "a failed dump must not reach curl")
                self.assertEqual(list(self.work.iterdir()), [])

    def test_missing_pg_dump_binary_fails_instead_of_uploading_an_empty_archive(self):
        (self.bin / "pg_dump").unlink()
        result = self.run_script(PATH=f"{self.bin}:/usr/bin:/bin")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.tmp / "curl.argv").exists())

    def test_upload_failure_is_reported_without_secrets(self):
        result = self.run_script(CURL_RC="22")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("upload failed", result.stderr)
        self.assertNotIn("sEcReT", result.stdout + result.stderr)
        self.assertEqual(list(self.work.iterdir()), [])

    def test_every_required_variable_is_enforced(self):
        for name in ("BACKUP_DATABASE_URL", "BACKUP_PASSPHRASE", "BACKUP_S3_ENDPOINT", "BACKUP_S3_BUCKET",
                     "BACKUP_S3_REGION", "BACKUP_S3_ACCESS_KEY_ID", "BACKUP_S3_SECRET_ACCESS_KEY"):
            for value in (None, ""):
                with self.subTest(name=name, value=value):
                    for leftover in self.tmp.glob("pg_dump.*"):
                        leftover.unlink()
                    result = self.run_script(**{name: value})
                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse((self.tmp / "pg_dump.argv").exists())

    def test_unsupported_connection_parameters_are_rejected_not_forwarded(self):
        for suffix in ("?options=-c%20statement_timeout%3D1", "?application_name=x", "?host=evil.example&sslmode=require"):
            with self.subTest(suffix=suffix):
                url = "postgresql://u:p@db.internal:5432/railway" + suffix
                result = self.run_script(BACKUP_DATABASE_URL=url)
                if suffix.startswith("?host="):
                    self.assertEqual(result.returncode, 0)
                    self.assertIn("PGHOST=evil.example", self.read("pg_dump.env"))
                else:
                    self.assertNotEqual(result.returncode, 0)

    def test_control_characters_in_s3_credentials_are_rejected(self):
        # (curl is still started concurrently with the failing credential helper, with an empty
        # config - the pipeline status is what makes the run fail.)
        result = self.run_script(BACKUP_S3_SECRET_ACCESS_KEY="abc\ndef")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("abc", result.stdout + result.stderr)

    def test_plain_http_endpoint_is_refused_by_curl_protocol_pin(self):
        self.assertEqual(self.run_script(BACKUP_S3_ENDPOINT="http://insecure.example").returncode, 0)
        self.assertIn("--proto =https", self.read("curl.argv"))

    def test_session_token_is_sent_as_header_through_stdin(self):
        self.assertEqual(self.run_script(BACKUP_S3_SESSION_TOKEN="tok-123").returncode, 0)
        self.assertIn('header = "x-amz-security-token: tok-123"', self.read("curl.stdin"))
        self.assertNotIn("tok-123", self.read("curl.argv"))

    def test_object_names_are_unique_per_run(self):
        names = set()
        for _ in range(3):
            self.assertEqual(self.run_script().returncode, 0)
            names.add(self.read("curl.argv").split("--url ")[1].split()[0])
        self.assertEqual(len(names), 3)

    def test_empty_dump_output_with_exit_zero_is_not_uploaded(self):
        # LOW: a pg_dump that exits 0 but prints nothing (broken wrapper, wrong binary) is gzipped,
        # encrypted and uploaded as a "successful" backup; there is no size/format sanity check.
        self.dump_file.write_bytes(b"")
        result = self.run_script()
        self.assertNotEqual(result.returncode, 0)

    def test_failure_diagnostics_reach_the_log(self):
        # LOW (operability): both pipelines run under `2>/dev/null`, so the Railway log only ever
        # says "Database backup creation failed." with no pg_dump error (auth, SSL, version mismatch).
        write_executable(self.bin, "pg_dump", 'echo "pg_dump: error: connection refused (diagnostic-marker)" >&2\nexit 1\n')
        result = self.run_script()
        self.assertIn("diagnostic-marker", result.stderr)


class ShellScriptHygieneTests(SimpleTestCase):
    scripts = sorted(DEPLOY_DIR.glob("*.sh"))

    def test_scripts_exist_and_have_unix_line_endings(self):
        self.assertEqual({p.name for p in self.scripts}, {"backup.sh", "run-digest.sh", "start-web.sh"})
        for script in self.scripts:
            with self.subTest(script=script.name):
                self.assertNotIn(b"\r", script.read_bytes())

    def test_scripts_fail_fast_and_do_not_put_secrets_on_command_lines(self):
        for script in self.scripts:
            text = script.read_text(encoding="utf-8")
            with self.subTest(script=script.name):
                self.assertRegex(text, r"(?m)^set -[a-z]*e[a-z]*u|^set -euo pipefail")
                self.assertNotRegex(text, r"\bcurl\b[^\n]*(-u|--user|-H|--header)\s")
                self.assertNotRegex(text, r"-pass\s+pass:|--password|PGPASSWORD=\S")
                self.assertNotRegex(text, r"(?m)^\s*(set -x|set -[a-z]*x)")
        self.assertIn("pipefail", (DEPLOY_DIR / "backup.sh").read_text())

    def test_digest_script_only_needs_database_url_and_execs_the_command(self):
        text = (DEPLOY_DIR / "run-digest.sh").read_text()
        self.assertIn("exec python manage.py send_telegram_digest", text)

    def test_railway_configs_point_at_existing_scripts_and_health_path(self):
        for name, script in (("railway.web.json", "start-web.sh"), ("railway.digest.json", "run-digest.sh"),
                             ("railway.backup.json", "backup.sh")):
            config = json.loads((DEPLOY_DIR / name).read_text())
            self.assertEqual(config["build"]["dockerfilePath"], "Dockerfile.railway", name)
            self.assertIn(f"/app/deploy/{script}", config["deploy"]["startCommand"], name)
        web = json.loads((DEPLOY_DIR / "railway.web.json").read_text())
        self.assertEqual(web["deploy"]["healthcheckPath"], "/healthz")
        self.assertNotIn("cronSchedule", web["deploy"])
        for name in ("railway.digest.json", "railway.backup.json"):
            config = json.loads((DEPLOY_DIR / name).read_text())
            self.assertIn("cronSchedule", config["deploy"])
            self.assertNotIn("healthcheckPath", config["deploy"])

    def test_image_installs_what_the_scripts_call(self):
        dockerfile = repo_text("Dockerfile.railway")
        for tool in ("bash", "curl", "gzip", "openssl", "postgresql-client"):
            self.assertIn(tool, dockerfile)
        self.assertIn("collectstatic", dockerfile)
        self.assertNotIn("seed.sql", dockerfile)
        self.assertNotRegex(dockerfile, r"(?im)^\s*(ENV|ARG)\s+\S*(SECRET|PASSWORD|TOKEN|KEY)\S*\s*=?\s*\S+")

    def test_line_endings_are_pinned_for_windows_checkouts(self):
        # LOW: core.autocrlf=true on the developer machine and no .gitattributes: a Windows checkout
        # turns the scripts into CRLF and `sh start-web.sh` dies with "set: Illegal option -" in a
        # locally built image.
        repo_text("Dockerfile.railway")  # skips when the repository root is not mounted
        attributes = REPO_ROOT / ".gitattributes"
        text = attributes.read_text() if attributes.exists() else ""
        self.assertTrue(re.search(r"\*\.sh\s+.*eol=lf", text))

    def test_collected_static_files_are_not_committable(self):
        # LOW: staticfiles/ (collectstatic output, regenerated in the image build) is not
        # in .gitignore, so `git add -A` would commit hashed build artefacts.
        repo_text("Dockerfile.railway")  # skips when the repository root is not mounted
        text = repo_text(".gitignore")
        if (BASE_DIR / ".gitignore").exists():
            text += "\n" + (BASE_DIR / ".gitignore").read_text()
        self.assertRegex(text, r"(?m)^/?staticfiles/?$")
