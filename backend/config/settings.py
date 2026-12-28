"""Local, authenticated databases and an unauthenticated mock API."""
import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv
from pydantic import SecretStr

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env", encoding="utf-8-sig")
load_dotenv(ROOT / ".env.django")
load_dotenv(ROOT / ".env.groq", encoding="utf-8-sig")
load_dotenv(ROOT / ".env.langsmith", encoding="utf-8-sig")

# Windows Application Control may disallow the bundled psycopg DLLs.
# Use the installed PostgreSQL client when available on this workstation.
pg_bin = Path(r"C:\Program Files\PostgreSQL\16\bin")
if os.name == "nt" and (pg_bin / "libpq.dll").is_file():
    os.environ.setdefault("PSYCOPG_IMPL", "python")
    os.environ["PATH"] = str(pg_bin) + os.pathsep + os.environ["PATH"]

SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
DEBUG = False
ALLOWED_HOSTS = ["127.0.0.1", "localhost", "[::1]"]
APPEND_SLASH = False
TIME_ZONE = "Asia/Kolkata"
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.AutoField"
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"
STATIC_URL = "/static/"

INSTALLED_APPS = [
    "django.contrib.admin", "django.contrib.auth", "django.contrib.contenttypes",
    "django.contrib.sessions", "django.contrib.messages", "django.contrib.staticfiles",
    "rest_framework", "drf_spectacular", "bookings", "calls",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
    ]},
}]
DATABASES = {"default": {
    "ENGINE": "django.db.backends.postgresql",
    "NAME": os.environ["POSTGRES_DB"],
    "USER": os.environ["POSTGRES_USER"],
    "PASSWORD": os.environ["POSTGRES_PASSWORD"],
    "HOST": "127.0.0.1",
    "PORT": 5433,
    "OPTIONS": {"connect_timeout": 3, "options": "-c statement_timeout=3000"},
}}
MONGO_DATABASE = "shramii"
GROQ_MODEL = os.getenv("GROQ_MODEL", "").strip()
GROQ_API_KEY = SecretStr(os.getenv("GROQ_API_KEY", "").strip())
LANGSMITH_API_KEY = SecretStr(os.getenv("LANGSMITH_API_KEY", "").strip())
LANGSMITH_PROJECT = os.getenv("LANGSMITH_PROJECT", "").strip() or "shramii-voice-agent"
LANGSMITH_ENDPOINT = os.getenv("LANGSMITH_ENDPOINT", "https://api.smith.langchain.com").strip().rstrip("/")
LANGSMITH_TRACING = os.getenv("LANGSMITH_TRACING", "").strip().lower() == "true"
# Only core.tracing may export runs. Automatic callbacks would include raw inputs.
os.environ["LANGSMITH_TRACING_V2"] = os.environ["LANGCHAIN_TRACING_V2"] = "false"
os.environ["LANGCHAIN_TRACING"] = "false"
# The SDK can log remote error bodies. Report only our fixed messages instead.
LOGGING = {
    "version": 1, "disable_existing_loggers": False,
    "handlers": {"discard": {"class": "logging.NullHandler"}},
    "loggers": {"langsmith": {"handlers": ["discard"], "propagate": False}},
}
CALL_RETRY_LIMIT = int(os.getenv("CALL_RETRY_LIMIT", "3"))
if CALL_RETRY_LIMIT < 1:
    raise ImproperlyConfigured("CALL_RETRY_LIMIT must be positive.")

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    # This local API has no cookie session. Reject cross-site HTML form writes.
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "EXCEPTION_HANDLER": "core.errors.handle_exception",
    "TEST_REQUEST_DEFAULT_FORMAT": "json",
}
SPECTACULAR_SETTINGS = {
    "TITLE": "Shramii Voice AI Agent", "VERSION": "0.1.0",
    "SERVE_INCLUDE_SCHEMA": False, "OAS_VERSION": "3.1.0",
}
