"""
Django settings for the Findit API.

Everything environment-specific is read from environment variables so the
same file works on a laptop, in Docker and on a server. See .env.example.
"""
import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def env(name, default=None):
    """An environment variable; empty counts as not set (hosting dashboards
    often create empty values for fields you leave blank)."""
    value = os.environ.get(name)
    return default if value is None or value.strip() == "" else value


def env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


_DEV_SECRET_KEYS = {"dev-only-insecure-key-change-me", "change-me-to-a-long-random-string"}
SECRET_KEY = env("DJANGO_SECRET_KEY", "dev-only-insecure-key-change-me")
DEBUG = env_bool("DJANGO_DEBUG", True)
if not DEBUG and SECRET_KEY in _DEV_SECRET_KEYS:
    raise ImproperlyConfigured(
        "Set DJANGO_SECRET_KEY to a long random value before running with DJANGO_DEBUG=false. "
        'Generate one with: python -c "import secrets; print(secrets.token_urlsafe(50))"'
    )
ALLOWED_HOSTS = [h.strip() for h in env("DJANGO_ALLOWED_HOSTS", "*").split(",") if h.strip()]

# GeoDjango needs the GDAL and GEOS C libraries. On Linux/macOS they are found
# automatically; on Windows point these at your OSGeo4W install if needed.
if env("GDAL_LIBRARY_PATH"):
    GDAL_LIBRARY_PATH = env("GDAL_LIBRARY_PATH")
if env("GEOS_LIBRARY_PATH"):
    GEOS_LIBRARY_PATH = env("GEOS_LIBRARY_PATH")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.gis",
    "rest_framework",
    "rest_framework.authtoken",
    "axes",
    "accounts",
    "lostfound",
    "chat",
    "web",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Serves the website's and the admin's CSS/JS efficiently under gunicorn.
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Must stay last: turns a locked-out log-in into the lockout response.
    "axes.middleware.AxesMiddleware",
]

# ------------------------------------------------- log-in lockout (axes) ---
# After 5 wrong passwords for the same (address, username) pair, that pair is
# locked for an hour. Locking on the pair, not the address alone, stops an
# attacker on a shared network (college Wi-Fi) from locking the owner out.
AUTHENTICATION_BACKENDS = [
    "axes.backends.AxesStandaloneBackend",  # must be first
    "django.contrib.auth.backends.ModelBackend",
]
AXES_FAILURE_LIMIT = int(env("AXES_FAILURE_LIMIT", "5"))
AXES_COOLOFF_TIME = int(env("AXES_COOLOFF_HOURS", "1"))
AXES_LOCKOUT_PARAMETERS = [["ip_address", "username"]]
AXES_RESET_ON_SUCCESS = True
AXES_LOCKOUT_CALLABLE = "web.security.lockout_response"
# Behind Render's proxy every request arrives from the load balancer, so axes
# must read the visitor from X-Forwarded-For, or it would see one address for
# everyone and lock out all visitors at once. Same function as the rate limit.
AXES_CLIENT_IP_CALLABLE = "web.throttling.client_address"
AXES_VERBOSE = False

# The admin's address. Moving it off /admin/ keeps it out of bot sweeps (the
# lockout above does the real protecting). Keep the value somewhere safe:
# the only way to recover it is to read this setting back.
ADMIN_URL = env("DJANGO_ADMIN_URL", "admin/").strip("/") + "/"

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# One DATABASE_URL (hosted setups such as Supabase) or the separate POSTGRES_*
# values (docker-compose, local Postgres).
if env("DATABASE_URL"):
    import dj_database_url

    DATABASES = {
        "default": dj_database_url.parse(
            env("DATABASE_URL"),
            engine="django.contrib.gis.db.backends.postgis",
            conn_max_age=int(env("DB_CONN_MAX_AGE", "60")),
            conn_health_checks=True,
            ssl_require=env_bool("DB_SSL_REQUIRE", True),
        )
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.contrib.gis.db.backends.postgis",
            "NAME": env("POSTGRES_DB", "ftl"),
            "USER": env("POSTGRES_USER", "ftl"),
            "PASSWORD": env("POSTGRES_PASSWORD", "ftl"),
            "HOST": env("POSTGRES_HOST", "localhost"),
            "PORT": env("POSTGRES_PORT", "5432"),
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = env("DJANGO_TIME_ZONE", "Asia/Kolkata")
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = Path(env("MEDIA_ROOT", str(BASE_DIR / "media")))

# Photos go to S3-compatible object storage when S3_BUCKET is set (Supabase
# Storage on the hosted setup), because hosts like Render's free tier wipe
# the server's own disk on every restart. Without it they're kept on disk.
S3_BUCKET = env("S3_BUCKET", "")
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}
if S3_BUCKET:
    # Newer boto3 adds checksum headers that some S3-compatible services
    # (Supabase, R2, MinIO) reject; only send them when a request needs them.
    os.environ.setdefault("AWS_REQUEST_CHECKSUM_CALCULATION", "when_required")
    os.environ.setdefault("AWS_RESPONSE_CHECKSUM_VALIDATION", "when_required")
    STORAGES["default"] = {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            "bucket_name": S3_BUCKET,
            "endpoint_url": env("S3_ENDPOINT_URL"),
            "access_key": env("S3_ACCESS_KEY_ID"),
            "secret_key": env("S3_SECRET_ACCESS_KEY"),
            "region_name": env("S3_REGION", "ap-south-1"),
            "signature_version": "s3v4",
            "addressing_style": "path",
            "default_acl": None,
            "file_overwrite": False,
            # Public bucket: photo links are plain URLs that never expire.
            "querystring_auth": False,
            # e.g. <project>.supabase.co/storage/v1/object/public/<bucket>
            "custom_domain": env("S3_PUBLIC_DOMAIN") or None,
            "object_parameters": {"CacheControl": "public, max-age=31536000, immutable"},
        },
    }

# Let Django serve uploaded photos (when on disk) and the admin's CSS itself
# (fine for a class project; use a CDN or Nginx for heavy traffic).
SERVE_MEDIA = env_bool("SERVE_MEDIA", True)
# Locally (runserver, tests) serve the website files straight from the app folders.
WHITENOISE_USE_FINDERS = DEBUG

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Uploaded photos are re-encoded server-side; keep the raw upload bounded.
DATA_UPLOAD_MAX_MEMORY_SIZE = 50 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.TokenAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticatedOrReadOnly",
    ],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 20,
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
        # Same scopes and rates as DRF's ScopedRateThrottle, counted in the
        # database so the limit holds across gunicorn workers and restarts.
        "web.throttling.DatabaseScopedRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": env("THROTTLE_ANON", "120/min"),
        "user": env("THROTTLE_USER", "600/min"),
        # Per network address. A whole class on one Wi-Fi shares an address, so
        # this is roomy enough for everyone to sign up during a demo.
        "auth": env("THROTTLE_AUTH", "30/min"),
        "comment": env("THROTTLE_COMMENT", "30/min"),
        "post_create": env("THROTTLE_POST_CREATE", "20/hour"),
        "claim": env("THROTTLE_CLAIM", "10/hour"),
        "message": env("THROTTLE_MESSAGE", "30/min"),
        "image_search": env("THROTTLE_IMAGE_SEARCH", "30/hour"),
    },
}

# App rules (see lostfound/models.py for how they are used).
# ---------------------------------------------------------------- email ---
# Sign-up codes are emailed. With no EMAIL_HOST_USER set, emails are printed
# in the server's log instead (see `docker compose logs api`), which is handy
# for a demo. Set the EMAIL_* values in .env to send real emails (Gmail needs
# an "app password", not your normal password).
EMAIL_HOST = env("EMAIL_HOST", "smtp.gmail.com")
EMAIL_PORT = int(env("EMAIL_PORT", "587"))
EMAIL_HOST_USER = env("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
EMAIL_TIMEOUT = 15
# Brevo sends over HTTPS, for hosts that block email ports (Render's free
# tier blocks 25, 465 and 587). Its sender address must be verified in Brevo.
BREVO_API_KEY = env("BREVO_API_KEY", "")
if BREVO_API_KEY:
    _default_backend = "accounts.email_backends.BrevoEmailBackend"
elif EMAIL_HOST_USER:
    _default_backend = "django.core.mail.backends.smtp.EmailBackend"
else:
    _default_backend = "django.core.mail.backends.console.EmailBackend"
EMAIL_BACKEND = env("EMAIL_BACKEND", _default_backend)
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", f"Findit <{EMAIL_HOST_USER or 'no-reply@localhost'}>")

# ---------------------------------------------------------------- HTTPS ---
# When the server sits behind an HTTPS proxy or tunnel (Cloudflare tunnel,
# Caddy, Nginx), trust its note that the visitor used HTTPS. Without this,
# photo links come back as http:// and the admin login fails its security
# check. Only turn it off if the server is reachable directly, with no proxy.
if env_bool("BEHIND_HTTPS_PROXY", True):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    USE_X_FORWARDED_HOST = True

FTL = {
    # New accounts must confirm their email with a 6-digit code before they
    # can log in. Turn off only for quick local testing.
    "REQUIRE_EMAIL_VERIFICATION": env_bool("FTL_REQUIRE_EMAIL_VERIFICATION", True),
    # Posts disappear from the feed after this many days unless renewed.
    "POST_LIFETIME_DAYS": int(env("FTL_POST_LIFETIME_DAYS", "30")),
    # "Kept it with me" posts show only an approximate area of this size.
    "APPROX_RADIUS_M": int(env("FTL_APPROX_RADIUS_M", "250")),
    # A post is hidden for review once this many different users report it.
    "AUTO_HIDE_REPORTS": int(env("FTL_AUTO_HIDE_REPORTS", "3")),
    "MAX_IMAGES_PER_POST": 5,
    "MAX_IMAGE_MB": 10,
    "IMAGE_MAX_SIDE_PX": 1600,
    # Lost <-> found matching. A new post is compared with open posts of the
    # other kind within this distance (the two places people pinned), and the
    # owner of the lost item is told about likely matches.
    "MATCH_RADIUS_M": int(env("FTL_MATCH_RADIUS_M", "1500")),
    # 0..1; how sure a match must be before anyone is told.
    "MATCH_MIN_SCORE": float(env("FTL_MATCH_MIN_SCORE", "0.5")),
    # Also email the owner of the lost item (at most this many a day).
    "MATCH_EMAILS": env_bool("FTL_MATCH_EMAILS", True),
    "MATCH_EMAILS_PER_DAY": int(env("FTL_MATCH_EMAILS_PER_DAY", "5")),
}

# Log to the console (Render shows it under Logs).
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": "WARNING"},
    "loggers": {"findit": {"handlers": ["console"], "level": "INFO", "propagate": False}},
}
