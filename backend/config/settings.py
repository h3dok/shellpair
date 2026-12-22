"""
Django settings for ShellPair.

All environment-specific values come from env vars (see ../.env.example).
Without DATABASE_URL / REDIS_URL the project falls back to SQLite and an
in-memory channel layer, so it runs locally without Docker.
"""

from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BASE_DIR.parent

env = environ.Env()
environ.Env.read_env(REPO_DIR / ".env")

SECRET_KEY = env("DJANGO_SECRET_KEY", default="dev-insecure-change-me")
DEBUG = env.bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])
CSRF_TRUSTED_ORIGINS = env.list("DJANGO_CSRF_TRUSTED_ORIGINS", default=["http://localhost:3000"])

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "channels",
    "apps.inventory",
    "apps.terminals",
    "apps.agent",
    "apps.vpn",
    "apps.notes",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    # Django's CSRF check plus "the Origin is the page itself", see config/same_origin.py.
    "config.same_origin.SameOriginCsrfMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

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

ASGI_APPLICATION = "config.asgi.application"

DATABASES = {
    "default": env.db_url_config(
        env("DATABASE_URL", default="") or f"sqlite:///{BASE_DIR / 'db.sqlite3'}"
    ),
}

REDIS_URL = env("REDIS_URL", default="")

if REDIS_URL:
    CHANNEL_LAYERS = {
        "default": {
            "BACKEND": "channels_redis.core.RedisChannelLayer",
            # redis-py 8 defaults socket_timeout to 5 s, the same as channels_redis's blocking
            # BZPOPMIN, so every idle receive() died with a TimeoutError and dropped the
            # WebSocket (the terminal reconnected and repainted every few seconds).
            "CONFIG": {"hosts": [{"address": REDIS_URL, "socket_timeout": 15}]},
        }
    }
else:
    CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
# The clock the agent is told the time by (each message of the operator is stamped with it) and
# the dates in host notes: the operator's own zone, not the hosts'.
TIME_ZONE = env("TIME_ZONE", default="Europe/Warsaw")
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "config.same_origin.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
}

# Chat requests carry pasted screenshots as base64 data URLs; Django's 2.5 MB default would
# reject them with a 400 as soon as one is a bit large.
DATA_UPLOAD_MAX_MEMORY_SIZE = env.int("DJANGO_DATA_UPLOAD_MAX_MEMORY_SIZE", default=32 * 1024 * 1024)

# ShellPair-specific
# Fernet key used to encrypt host credentials at rest. Generate with:
#   uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
SHELLPAIR_CREDENTIALS_KEY = env("SHELLPAIR_CREDENTIALS_KEY", default="")
# Directory the agent may read/write on the backend host.
SHELLPAIR_WORKSPACE_DIR = Path(env("SHELLPAIR_WORKSPACE_DIR", default=str(REPO_DIR / "workspace")))

# The users' notes (apps/notes): one folder per user, the file tree of the sidebar.
SHELLPAIR_NOTES_DIR = Path(env("SHELLPAIR_NOTES_DIR", default=str(REPO_DIR / "notes")))

# Updates (config/updates.py): the GitHub repository with the releases, and the folder shared with
# upgrade.sh on the host.
SHELLPAIR_REPO_URL = env(
    "SHELLPAIR_REPO_URL", default="https://github.com/h3dok/shellpair"
).removesuffix(".git")
SHELLPAIR_UPDATE_DIR = Path(env("SHELLPAIR_UPDATE_DIR", default=str(REPO_DIR / "update")))

# Agent file tools (see apps/agent/files_tools.py). `transfer` streams host to host through the
# backend, so it is capped; bigger moves go over a direct SSH key between the hosts.
SHELLPAIR_TRANSFER_MAX_BYTES = env.int("SHELLPAIR_TRANSFER_MAX_BYTES", default=512 * 1024 * 1024)
SHELLPAIR_TRANSFER_TIMEOUT = env.int("SHELLPAIR_TRANSFER_TIMEOUT", default=1800)  # seconds per call
# What the agent adds to the user's notes (get_file, notes_write): limit per file.
SHELLPAIR_FILES_MAX_BYTES = env.int("SHELLPAIR_FILES_MAX_BYTES", default=2 * 1024**3)
# Extra remote path patterns (fnmatch, comma separated) that need the operator's approval to
# read or change, on top of the built-in list in apps/agent/file_policy.py.
SHELLPAIR_SENSITIVE_PATHS = env.list("SHELLPAIR_SENSITIVE_PATHS", default=[])
# Context compaction (apps/agent/compaction.py): when a request's input passes this many tokens
# the provider (Anthropic, OpenAI) summarizes the conversation and later requests send the summary instead of the full
# history. 0 turns it off; the API's minimum is 50000.
SHELLPAIR_COMPACT_TOKENS = env.int("SHELLPAIR_COMPACT_TOKENS", default=100_000)
# External MCP servers (Settings): networks the backend refuses to connect to, checked when it
# connects (so DNS tricks do not help). Link-local covers cloud metadata endpoints; private ranges
# stay allowed because internal MCP servers are the point.
SHELLPAIR_MCP_BLOCKED_NETWORKS = env.list(
    "SHELLPAIR_MCP_BLOCKED_NETWORKS", default=["169.254.0.0/16", "fe80::/10"]
)
