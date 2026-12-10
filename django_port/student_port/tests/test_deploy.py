import os
from unittest.mock import patch

from django.conf import settings
from django.contrib.sessions.backends.db import SessionStore
from django.db import OperationalError
from django.http import HttpResponse
from django.middleware.csrf import get_token
from django.test import AsyncClient, Client, SimpleTestCase, TestCase, override_settings
from django.urls import include, path, reverse

from student_port.settings import BASE_DIR, database_settings


def set_cookies(request):
    request.session["deploy_test"] = True
    get_token(request)
    return HttpResponse("ok")


urlpatterns = [
    path("deploy-test-cookies/", set_cookies),
    path("", include("student_port.urls")),
]


def production_settings():
    # Evaluate the same environment-based defaults as a production process.
    import runpy

    with patch.dict(os.environ, {
        "DJANGO_DEBUG": "0",
        "DJANGO_SECRET_KEY": "k8Zp2vQ9xLw4TnR7sYb1HcJ6mDfGa3UeVi5oXz0NqWtB-yAhEjSgMlKrCdPu",
        "DJANGO_ALLOWED_HOSTS": "vocab.example",
        "DJANGO_CSRF_TRUSTED_ORIGINS": "https://vocab.example",
        "PRONUNCIATION_PROVIDER": "unconfigured",
        "PRONUNCIATION_SIGNING_SECRET": "",
    }):
        return runpy.run_path(str(BASE_DIR / "student_port" / "settings.py"))


class DeploymentSettingsTests(SimpleTestCase):
    def test_database_url_decodes_credentials_and_keeps_ssl_options(self):
        config = database_settings(
            "postgresql://vocab%5Fapp:a%40b%3Ac%2F%2B%25%23@db.example:5433/"
            "vocab%20db?sslmode=require&application_name=vocab+web"
        )
        self.assertEqual(config, {
            "ENGINE": "django.db.backends.postgresql",
            "HOST": "db.example",
            "PORT": "5433",
            "NAME": "vocab db",
            "USER": "vocab_app",
            "PASSWORD": "a@b:c/+%#",
            "OPTIONS": {"sslmode": "require", "application_name": "vocab web"},
        })

    def test_empty_database_url_uses_compose_variables(self):
        with patch.dict(os.environ, {
            "PGHOST": "db",
            "PGPORT": "5432",
            "PGDATABASE": "vocab_django",
            "PGUSER": "vocab",
            "PGPASSWORD": "fixture-value",
        }):
            self.assertEqual(database_settings(""), {
                "ENGINE": "django.db.backends.postgresql",
                "HOST": "db",
                "PORT": "5432",
                "NAME": "vocab_django",
                "USER": "vocab",
                "PASSWORD": "fixture-value",
            })

    def test_whitenoise_is_connected_and_uses_manifest_in_production(self):
        self.assertIn("whitenoise.middleware.WhiteNoiseMiddleware", settings.MIDDLEWARE)
        production = production_settings()
        self.assertEqual(production["STATIC_ROOT"], BASE_DIR / "staticfiles")
        self.assertEqual(
            production["STORAGES"]["staticfiles"]["BACKEND"],
            "whitenoise.storage.CompressedManifestStaticFilesStorage",
        )


class DeploymentHttpTests(TestCase):
    def test_healthcheck_queries_database_without_reading_session(self):
        client = Client()
        client.cookies[settings.SESSION_COOKIE_NAME] = "a" * 32
        with patch.object(SessionStore, "load") as load:
            with self.assertNumQueries(1) as queries:
                response = client.get(reverse("healthz"))
        load.assert_not_called()
        self.assertEqual(queries.captured_queries[0]["sql"].strip().lower(), "select 1")
        self.assertContains(response, "ok")
        self.assertEqual(response.content, b"ok")
        self.assertEqual(response.headers["Content-Type"], "text/plain")
        self.assertFalse(response.cookies)

    async def test_async_healthcheck_ignores_session_cookie(self):
        client = AsyncClient()
        client.cookies[settings.SESSION_COOKIE_NAME] = "a" * 32
        with patch.object(SessionStore, "aload") as load:
            response = await client.get(reverse("healthz"))
        load.assert_not_called()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"ok")
        self.assertFalse(response.cookies)

    def test_healthcheck_reports_database_failure(self):
        with patch("student_port.csp.connection.cursor", side_effect=OperationalError):
            response = Client().get(reverse("healthz"))
        self.assertContains(response, "unavailable", status_code=503)

    def test_healthcheck_rejects_post(self):
        response = Client().post(reverse("healthz"))
        self.assertEqual(response.status_code, 405)

    def test_login_has_content_security_policy(self):
        response = Client().get(reverse("login"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Content-Security-Policy"], (
            "default-src 'self'; img-src 'self' https: data:; "
            "media-src 'self' https: blob:; connect-src 'self'; "
            "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        ))

    def test_production_proxy_hsts_and_secure_cookies(self):
        production = production_settings()
        security_settings = {
            name: production[name]
            for name in (
                "DEBUG",
                "SECURE_PROXY_SSL_HEADER",
                "SECURE_SSL_REDIRECT",
                "SECURE_REDIRECT_EXEMPT",
                "SECURE_HSTS_SECONDS",
                "SECURE_HSTS_INCLUDE_SUBDOMAINS",
                "SESSION_COOKIE_SECURE",
                "CSRF_COOKIE_SECURE",
            )
        }
        with override_settings(ROOT_URLCONF=__name__, **security_settings):
            client = Client()
            path = "/deploy-test-cookies/"
            response = client.get(path)
            self.assertRedirects(
                response, f"https://testserver{path}", status_code=301,
                fetch_redirect_response=False,
            )
            self.assertEqual(client.get(reverse("healthz")).status_code, 200)
            response = client.get(path, HTTP_X_FORWARDED_PROTO="https")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.headers["Strict-Transport-Security"],
                "max-age=31536000; includeSubDomains",
            )
            self.assertTrue(response.cookies[settings.SESSION_COOKIE_NAME]["secure"])
            self.assertTrue(response.cookies[settings.CSRF_COOKIE_NAME]["secure"])
