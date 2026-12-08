import os
from datetime import timedelta

from dotenv import load_dotenv

load_dotenv()

# Dev-only fallback; create_app() refuses it unless debug mode is on.
DEV_SECRET_KEY = "dev-only-insecure-key"


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", DEV_SECRET_KEY)
    JWT_SECRET_KEY = os.environ.get("JWT_SECRET_KEY") or SECRET_KEY
    JWT_ACCESS_TOKEN_EXPIRES = timedelta(hours=int(os.environ.get("JWT_EXPIRES_HOURS", "8")))

    # DATABASE_URL (e.g. Postgres when deployed); unset means a SQLite file in app.instance_path.
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL") or None
    DATABASE_FILENAME = os.environ.get("DATABASE_FILENAME", "emp.sqlite3")
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    # A hosted Postgres (Neon) closes idle connections when it suspends; test each before use.
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}

    # Times are stored as naive UTC; the API and pages use this fixed offset.
    TIMEZONE_OFFSET_MINUTES = int(os.environ.get("TIMEZONE_OFFSET_MINUTES", "330"))
    TIMEZONE_NAME = os.environ.get("TIMEZONE_NAME", "IST")

    # Redis: caching. "memory://" uses an in-process dict.
    REDIS_URL = os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0")
    CACHE_DEFAULT_TTL = int(os.environ.get("CACHE_DEFAULT_TTL", "300"))
    CACHE_STATS_TTL = int(os.environ.get("CACHE_STATS_TTL", "60"))

    CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL", "redis://127.0.0.1:6379/1")
    CELERY_RESULT_BACKEND = os.environ.get("CELERY_RESULT_BACKEND", "redis://127.0.0.1:6379/2")
    CELERY_TIMEZONE = os.environ.get("CELERY_TIMEZONE", "Asia/Kolkata")
    CELERY_TASK_ALWAYS_EAGER = False
    # Local time for the daily reminder job.
    REMINDER_HOUR = int(os.environ.get("REMINDER_HOUR", "18"))
    REMINDER_MINUTE = int(os.environ.get("REMINDER_MINUTE", "0"))

    # Create the single Admin from ADMIN_EMAIL / ADMIN_PASSWORD on startup if none exists.
    AUTO_CREATE_ADMIN = True

    APP_BASE_URL = os.environ.get("APP_BASE_URL", "http://127.0.0.1:5000")
    # Header holding the real client address, set by the proxy in front of the app
    # (True-Client-IP on Render). Only set it where that proxy overwrites the header;
    # otherwise clients could fake it and dodge the login limit.
    CLIENT_IP_HEADER = os.environ.get("CLIENT_IP_HEADER") or None

    # Email (MailHog/Mailpit listens on 1025 by default).
    MAIL_SERVER = os.environ.get("MAIL_SERVER", "localhost")
    MAIL_PORT = int(os.environ.get("MAIL_PORT", "1025"))
    MAIL_USERNAME = os.environ.get("MAIL_USERNAME") or None
    MAIL_PASSWORD = os.environ.get("MAIL_PASSWORD") or None
    MAIL_USE_TLS = os.environ.get("MAIL_USE_TLS", "0") == "1"
    MAIL_DEFAULT_SENDER = os.environ.get("MAIL_DEFAULT_SENDER", "EMP <no-reply@emp.local>")
    # When true, emails are recorded in app.extensions["outbox"] instead of sent.
    MAIL_SUPPRESS_SEND = os.environ.get("MAIL_SUPPRESS_SEND", "0") == "1"


class TestConfig(Config):
    TESTING = True
    SECRET_KEY = "test-secret-key"
    JWT_SECRET_KEY = "test-jwt-secret-key-that-is-long-enough"
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    REDIS_URL = "memory://"
    CELERY_BROKER_URL = "memory://"
    CELERY_RESULT_BACKEND = "cache+memory://"
    CELERY_TASK_ALWAYS_EAGER = True
    MAIL_SUPPRESS_SEND = True
    AUTO_CREATE_ADMIN = False
