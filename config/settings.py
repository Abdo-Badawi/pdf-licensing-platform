"""
Django settings for the PDF Licensing Platform.

Revision 4 of the backend specification is normative:
- Django + DRF + PostgreSQL (SQLite fallback for local development)
- Server-rendered dashboard, no SPA / Redis / Celery
- Ed25519 entitlement signing
- Bilingual (Arabic / English) storage and UI
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from urllib.parse import urlparse

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: str = "") -> list[str]:
    raw = os.getenv(name, default)
    return [item.strip() for item in raw.split(",") if item.strip()]


SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "dev-only-insecure-secret-key-change-me")
DEBUG = env_bool("DJANGO_DEBUG", True)
TESTING = "test" in sys.argv or os.getenv("RUNNING_TESTS") == "1"
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1],testserver")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS", "")

# ---------------------------------------------------------------------------
# Applications
# ---------------------------------------------------------------------------
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "rest_framework",
    "accounts",
    "partners",
    "customers",
    "licenses",
    "notifications",
    "releases",
    "audit",
    "platform_settings",
    "api",
    "dashboard",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "accounts.middleware.SessionTimeoutMiddleware",
    "accounts.middleware.ViewOnlyGuardMiddleware",
    "accounts.middleware.SecurityHeadersMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "django.template.context_processors.i18n",
                "dashboard.context_processors.platform_context",
            ],
            "builtins": ["dashboard.templatetags.platform_tags"],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# ---------------------------------------------------------------------------
# Database — PostgreSQL in production, SQLite for local development/tests
# ---------------------------------------------------------------------------
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()

if DATABASE_URL.startswith(("postgres://", "postgresql://")):
    parsed = urlparse(DATABASE_URL)
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": parsed.path.lstrip("/"),
            "USER": parsed.username or "",
            "PASSWORD": parsed.password or "",
            "HOST": parsed.hostname or "localhost",
            "PORT": parsed.port or "5432",
            "CONN_MAX_AGE": 60,
            "ATOMIC_REQUESTS": False,
        }
    }
elif DATABASE_URL.startswith("sqlite"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": DATABASE_URL.split("///", 1)[-1] or (BASE_DIR / "db.sqlite3"),
        }
    }
elif DATABASE_URL:
    raise ImproperlyConfigured("DATABASE_URL must start with postgres:// or sqlite://")
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

if os.getenv("DB_CONN_MAX_AGE"):
    DATABASES["default"]["CONN_MAX_AGE"] = int(os.getenv("DB_CONN_MAX_AGE", "60"))

# Database-backed cache keeps rate limits and nonces shared without Redis.
if TESTING or DEBUG:
    # Local development needs no extra table; production uses the shared DB cache.
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.db.DatabaseCache",
            "LOCATION": "platform_cache",
        }
    }

# ---------------------------------------------------------------------------
# Authentication and security
# ---------------------------------------------------------------------------
AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = ["accounts.backends.EmailOrUsernameBackend"]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
    {"NAME": "accounts.validators.BreachedPasswordValidator"},
]

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
    "django.contrib.auth.hashers.ScryptPasswordHasher",
]

LOGIN_URL = "dashboard:login"
LOGIN_REDIRECT_URL = "dashboard:home"
LOGOUT_REDIRECT_URL = "dashboard:login"

CSRF_FAILURE_VIEW = "dashboard.views_auth.csrf_failure"
SESSION_COOKIE_NAME = "pdflic_session"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_AGE = 12 * 60 * 60
SESSION_SAVE_EVERY_REQUEST = True
SESSION_EXPIRE_AT_BROWSER_CLOSE = False
SESSION_IDLE_TIMEOUT_S = int(os.getenv("SESSION_IDLE_TIMEOUT_S", str(30 * 60)))
SESSION_ABSOLUTE_TIMEOUT_S = int(os.getenv("SESSION_ABSOLUTE_TIMEOUT_S", str(12 * 60 * 60)))
SESSION_ADMIN_ABSOLUTE_TIMEOUT_S = int(
    os.getenv("SESSION_ADMIN_ABSOLUTE_TIMEOUT_S", str(8 * 60 * 60))
)

CSRF_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_HTTPONLY = False
SECURE_SSL_REDIRECT = env_bool("DJANGO_SECURE_SSL_REDIRECT", False)
SECURE_HSTS_SECONDS = int(os.getenv("DJANGO_HSTS_SECONDS", "31536000" if not DEBUG else "0"))
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG
SECURE_HSTS_PRELOAD = not DEBUG
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
X_FRAME_OPTIONS = "DENY"
DATA_UPLOAD_MAX_MEMORY_SIZE = 512 * 1024 * 1024  # APK uploads
FILE_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024

CSP_POLICY = (
    "default-src 'self'; "
    "img-src 'self' data:; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self' 'unsafe-inline'; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)

# ---------------------------------------------------------------------------
# Internationalisation — Arabic and English (UI and data)
# ---------------------------------------------------------------------------
LANGUAGE_CODE = "en"
LANGUAGES = [
    ("en", "English"),
    ("ar", "العربية"),
]
LOCALE_PATHS = [BASE_DIR / "locale"]
USE_I18N = True
USE_TZ = True
TIME_ZONE = "UTC"
DEFAULT_USER_TIMEZONE = os.getenv("DEFAULT_USER_TIMEZONE", "Africa/Cairo")

# ---------------------------------------------------------------------------
# Static and media
# ---------------------------------------------------------------------------
STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage" if not DEBUG else "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
MEDIA_URL = "media/"
MEDIA_ROOT = Path(os.getenv("MEDIA_ROOT", str(BASE_DIR / "private_media")))
if not MEDIA_ROOT.is_absolute():
    MEDIA_ROOT = BASE_DIR / MEDIA_ROOT
APK_STORAGE_ROOT = MEDIA_ROOT / "apks"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------------------------------------------------------------------------
# Email — console in development, SMTP in production
# ---------------------------------------------------------------------------
EMAIL_BACKEND = os.getenv("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
EMAIL_HOST = os.getenv("EMAIL_HOST", "")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "licensing@example.com")
DASHBOARD_HOST = os.getenv("DASHBOARD_HOST", "localhost:8000")

# ---------------------------------------------------------------------------
# Platform-specific settings
# ---------------------------------------------------------------------------
API_VERSION = "1"
SUPPORTED_API_VERSIONS = {"1"}
API_MAX_BODY_BYTES = int(os.getenv("API_MAX_BODY_BYTES", str(256 * 1024)))
CHALLENGE_TTL_SECONDS = int(os.getenv("CHALLENGE_TTL_SECONDS", "120"))
SYNC_RETENTION_PER_ACTIVATION = int(os.getenv("SYNC_RETENTION_PER_ACTIVATION", "2"))

# Ed25519 signing key registry. Production keys MUST come from the environment
# or a secret manager. A local key file is created for development only.
ENTITLEMENT_SIGNING_KID = os.getenv("ENTITLEMENT_SIGNING_KID", "k1")
ENTITLEMENT_SIGNING_KEYS_JSON = os.getenv("ENTITLEMENT_SIGNING_KEYS_JSON", "")
ENTITLEMENT_SIGNING_KEY_FILE = Path(
    os.getenv("ENTITLEMENT_SIGNING_KEY_FILE", str(BASE_DIR / "secrets" / "entitlement_ed25519.pem"))
)
if not ENTITLEMENT_SIGNING_KEY_FILE.is_absolute():
    ENTITLEMENT_SIGNING_KEY_FILE = BASE_DIR / ENTITLEMENT_SIGNING_KEY_FILE
REQUIRE_ENV_SIGNING_KEY = env_bool("REQUIRE_ENV_SIGNING_KEY", False)

DEFAULT_EXPIRY_TIMEZONE = os.getenv("DEFAULT_EXPIRY_TIMEZONE", "Africa/Cairo")
DEFAULT_SYNC_INTERVAL_SECONDS = int(os.getenv("DEFAULT_SYNC_INTERVAL_SECONDS", str(24 * 3600)))
DEFAULT_OFFLINE_GRACE_SECONDS = int(os.getenv("DEFAULT_OFFLINE_GRACE_SECONDS", str(30 * 24 * 3600)))
DEFAULT_SYNC_WARNING_OFFSETS = [7 * 86400, 3 * 86400, 86400]
DEFAULT_EXPIRY_WARNING_OFFSETS = [3 * 86400, 2 * 86400, 86400]
DEFAULT_MAX_DEVICES = 1
DEFAULT_STALE_SYNC_DAYS = int(os.getenv("DEFAULT_STALE_SYNC_DAYS", "35"))
RECOVERY_REVIEW_WINDOW_DAYS = 30
RECOVERY_REVIEW_LIMIT = 3
LOGIN_MAX_FAILURES = int(os.getenv("LOGIN_MAX_FAILURES", "5"))
LOGIN_IP_MAX_FAILURES = int(os.getenv("LOGIN_IP_MAX_FAILURES", "25"))
LOGIN_LOCKOUT_SECONDS = int(os.getenv("LOGIN_LOCKOUT_SECONDS", str(15 * 60)))
STEP_UP_MAX_AGE_SECONDS = 5 * 60

APP_VERSION_NAME = "1.0.0"
EXPECTED_APK_SIGNING_CERT_SHA256 = os.getenv("EXPECTED_APK_SIGNING_CERT_SHA256", "")

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.AllowAny"],
    "UNAUTHENTICATED_USER": None,
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "EXCEPTION_HANDLER": "api.exceptions.platform_exception_handler",
}

SILENCED_SYSTEM_CHECKS = ["security.W004"] if DEBUG else []

# ---------------------------------------------------------------------------
# Logging — never log activation codes or raw identity signals
# ---------------------------------------------------------------------------
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "{levelname} {asctime} {name} {message}",
            "style": "{",
        }
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "verbose"},
    },
    "root": {"handlers": ["console"], "level": os.getenv("LOG_LEVEL", "INFO")},
    "loggers": {
        "django.request": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "django.security": {"handlers": ["console"], "level": "WARNING", "propagate": False},
    },
}

MESSAGE_STORAGE = "django.contrib.messages.storage.session.SessionStorage"
