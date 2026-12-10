import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
DEBUG = os.environ.get("DJANGO_DEBUG") == "1"
ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
    if host.strip()
]
CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get(
        "DJANGO_CSRF_TRUSTED_ORIGINS",
        "http://localhost:8010,http://127.0.0.1:8010",
    ).split(",")
    if origin.strip()
]
ROOT_URLCONF = "student_port.urls"

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.staticfiles",
    "student_port.apps.StudentPortConfig",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "student_port.api.PronunciationUploadMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "student_port.middleware.RevokedSessionMiddleware",
    "student_port.middleware.NoStoreForAuthenticatedMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "student_port.roles.staff_nav",
    ]},
}]
DATABASES = {"default": {
    "ENGINE": "django.db.backends.postgresql",
    "HOST": os.environ.get("PGHOST", "127.0.0.1"),
    "PORT": os.environ.get("PGPORT", "5432"),
    "NAME": os.environ["PGDATABASE"],
    "USER": os.environ["PGUSER"],
    "PASSWORD": os.environ["PGPASSWORD"],
}}

AUTH_USER_MODEL = "student_port.Account"
# Requires an active profile and a role in public.user_roles on top of the password.
AUTHENTICATION_BACKENDS = ["student_port.backends.AccountBackend"]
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
SESSION_COOKIE_AGE = 14 * 24 * 60 * 60
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG

PRONUNCIATION_PROVIDER = os.environ.get("PRONUNCIATION_PROVIDER", "unconfigured")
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
    from django.core.exceptions import ImproperlyConfigured

    if PRONUNCIATION_PROVIDER == "mock":
        raise ImproperlyConfigured("PRONUNCIATION_PROVIDER=mock is only allowed with DJANGO_DEBUG=1")
    if PRONUNCIATION_SIGNING_SECRET and (
        len(PRONUNCIATION_SIGNING_SECRET) < 32 or "insecure" in PRONUNCIATION_SIGNING_SECRET
    ):
        raise ImproperlyConfigured("Set a random PRONUNCIATION_SIGNING_SECRET of 32+ characters")

# API v1 contract, mounted read-only from the repository's openapi/ folder (compose.yaml).
OPENAPI_PATH = os.environ.get("OPENAPI_PATH", "/legacy/openapi/v1.json")
