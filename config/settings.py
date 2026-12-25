import os
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

from django.core.exceptions import ImproperlyConfigured

from apps.core.csp import HEALTHCHECK_ROUTE

BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
DEBUG = os.environ.get("DJANGO_DEBUG") == "1"

# Outside local development the secret key must be a real random value: the compose key is public
# in the repository. The image build generates a throwaway random key for collectstatic.
_PLACEHOLDER_SECRET_KEYS = {
    "changeme", "change-me", "change_me", "secret", "secretkey", "secret-key", "secret_key",
    "password", "default", "django", "development", "dev", "test", "example", "placeholder",
    "your-secret-key", "replace-me", "replaceme", "todo",
}
if not DEBUG:
    if (
        len(SECRET_KEY) < 50
        or len(set(SECRET_KEY)) < 5
        or "insecure" in SECRET_KEY.lower()
        or SECRET_KEY.strip().lower() in _PLACEHOLDER_SECRET_KEYS
    ):
        raise ImproperlyConfigured(
            "DJANGO_SECRET_KEY must be a random value of at least 50 characters "
            "(at least 5 distinct characters, not a placeholder)."
        )
    for _name in ("DJANGO_ALLOWED_HOSTS", "DJANGO_CSRF_TRUSTED_ORIGINS"):
        if not os.environ.get(_name, "").strip():
            raise ImproperlyConfigured(f"{_name} must be set when DJANGO_DEBUG is not 1.")


def _env_list(name, default):
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


ALLOWED_HOSTS = _env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = _env_list(
    "DJANGO_CSRF_TRUSTED_ORIGINS", "http://localhost:8010,http://127.0.0.1:8010"
)
ROOT_URLCONF = "config.urls"

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.staticfiles",
    "apps.accounts.apps.AccountsConfig",
    "apps.core",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "apps.core.csp.ContentSecurityPolicyMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "apps.api.views.PronunciationUploadMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.core.middleware.RevokedSessionMiddleware",
    "apps.core.middleware.NoStoreForAuthenticatedMiddleware",
    "apps.core.middleware.InvalidInputMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "apps.accounts.roles.staff_nav",
    ]},
}]


def database_settings(database_url):
    engine = "django.db.backends.postgresql"
    if not database_url:
        return {
            "ENGINE": engine,
            "HOST": os.environ.get("PGHOST", "127.0.0.1"),
            "PORT": os.environ.get("PGPORT", "5432"),
            "NAME": os.environ["PGDATABASE"],
            "USER": os.environ["PGUSER"],
            "PASSWORD": os.environ["PGPASSWORD"],
        }

    database_url = database_url.strip()
    try:
        url = urlsplit(database_url)
        if url.scheme not in {"postgres", "postgresql"} or url.fragment:
            raise ValueError
        name = unquote(url.path.removeprefix("/"))
        if not name or "/" in url.path[1:]:
            raise ValueError
        return {
            "ENGINE": engine,
            "HOST": unquote(url.hostname or ""),
            "PORT": str(url.port) if url.port is not None else "",
            "NAME": name,
            "USER": unquote(url.username or ""),
            "PASSWORD": unquote(url.password or ""),
            "OPTIONS": dict(parse_qsl(url.query, keep_blank_values=True)),
        }
    except ValueError:
        raise ImproperlyConfigured("DATABASE_URL must be a valid PostgreSQL URL.") from None


DATABASES = {"default": database_settings(os.environ.get("DATABASE_URL"))}
if not DEBUG:
    # A dead database must fail /healthz and requests fast instead of hanging on connect.
    DATABASES["default"].setdefault("OPTIONS", {}).setdefault("connect_timeout", 5)

if os.environ.get("DJANGO_WEB_POOL") == "1":
    from config.capacity import web_capacity

    pool, _ = web_capacity(os.environ)
    DATABASES["default"].setdefault("OPTIONS", {})["pool"] = pool
    DATABASES["default"]["CONN_MAX_AGE"] = 0
    DATABASES["default"]["CONN_HEALTH_CHECKS"] = True

# Allow one warm dashboard per student during a school-wide burst.
CACHES = {"default": {
    "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
    "OPTIONS": {"MAX_ENTRIES": 2048},
}}

AUTH_USER_MODEL = "student_port.Account"
# Requires an active profile and a role in public.user_roles on top of the password.
AUTHENTICATION_BACKENDS = ["apps.accounts.backends.AccountBackend"]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": (
            "django.contrib.staticfiles.storage.StaticFilesStorage"
            if DEBUG
            else "whitenoise.storage.CompressedManifestStaticFilesStorage"
        ),
    },
}
WHITENOISE_AUTOREFRESH = DEBUG
WHITENOISE_USE_FINDERS = DEBUG

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.BCryptPasswordHasher",
]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "today"
LOGOUT_REDIRECT_URL = "login"
LANGUAGE_CODE = "ru"
TIME_ZONE = "Asia/Tashkent"
USE_TZ = True
RAILWAY_EDGE = bool(os.environ.get("RAILWAY_SERVICE_ID")) and not DEBUG
SESSION_COOKIE_AGE = 14 * 24 * 60 * 60
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SECURE_PROXY_SSL_HEADER = None if DEBUG else ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = not DEBUG
SECURE_REDIRECT_EXEMPT = [rf"^{HEALTHCHECK_ROUTE}$"]
SECURE_HSTS_SECONDS = 0 if DEBUG else 365 * 24 * 60 * 60
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG

DATA_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "standard": {"format": "%(levelname)s %(name)s %(message)s"},
        "request": {"format": "%(levelname)s %(name)s"},
    },
    "handlers": {
        "stdout": {
            "class": "logging.StreamHandler",
            "stream": "ext://sys.stdout",
            "formatter": "standard",
        },
        "request_stdout": {
            "class": "logging.StreamHandler",
            "stream": "ext://sys.stdout",
            "formatter": "request",
        },
    },
    "root": {"handlers": ["stdout"], "level": "INFO"},
    "loggers": {
        "django": {"handlers": ["stdout"], "level": "INFO", "propagate": False},
        "django.request": {
            "handlers": ["request_stdout"], "level": "WARNING", "propagate": False,
        },
        "django.security": {
            "handlers": ["request_stdout"], "level": "WARNING", "propagate": False,
        },
        "django.server": {
            "handlers": ["request_stdout"], "level": "WARNING", "propagate": False,
        },
        "django.db.backends": {"handlers": [], "level": "WARNING", "propagate": False},
    },
}

PRONUNCIATION_PROVIDER = os.environ.get("PRONUNCIATION_PROVIDER", "unconfigured")
# Minutes between finishing the word cards and the check; 0 turns the pause off.
CHECK_DELAY_MINUTES = int(os.environ.get("CHECK_DELAY_MINUTES", "10"))
PRONUNCIATION_SIGNING_SECRET = os.environ.get("PRONUNCIATION_SIGNING_SECRET", "")
PRONUNCIATION_MIN_CONFIDENCE = os.environ.get("PRONUNCIATION_MIN_CONFIDENCE", "0.6")
VOSK_SERVICE_URL = os.environ.get("VOSK_SERVICE_URL", "")
VOSK_SERVICE_TOKEN = os.environ.get("VOSK_SERVICE_TOKEN", "")

# Telegram (stage 6). TELEGRAM_NOTIFICATIONS_ENABLED must be exactly "true" to send anything.
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_WEBHOOK_SECRET = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "")
TELEGRAM_NOTIFICATIONS_ENABLED = os.environ.get("TELEGRAM_NOTIFICATIONS_ENABLED", "")
CRON_SECRET = os.environ.get("CRON_SECRET", "")

# Outside local development, refuse dev-only pronunciation settings: the mock provider marks any
# recording correct, and a known signing key lets anyone forge signed results (stage 5 review).
if not DEBUG:
    if PRONUNCIATION_PROVIDER == "mock":
        raise ImproperlyConfigured("PRONUNCIATION_PROVIDER=mock is only allowed with DJANGO_DEBUG=1")
    if PRONUNCIATION_SIGNING_SECRET and (
        len(PRONUNCIATION_SIGNING_SECRET) < 32 or "insecure" in PRONUNCIATION_SIGNING_SECRET
    ):
        raise ImproperlyConfigured("Set a random PRONUNCIATION_SIGNING_SECRET of 32+ characters")

# API v1 contract, mounted read-only from the repository's openapi/ folder (compose.yaml).
OPENAPI_PATH = os.environ.get("OPENAPI_PATH", "/legacy/openapi/v1.json")

CSRF_FAILURE_VIEW = "apps.core.errors.csrf_failure"
