import os

from dotenv import load_dotenv

load_dotenv()


class Config:
    # Dev-only fallback; set a real SECRET_KEY in .env for anything else.
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-insecure-key")

    # Left as None so create_app() can place the SQLite file in app.instance_path.
    SQLALCHEMY_DATABASE_URI = None
    DATABASE_FILENAME = os.environ.get("DATABASE_FILENAME", "emp.sqlite3")
    SQLALCHEMY_TRACK_MODIFICATIONS = False


class TestConfig(Config):
    TESTING = True
    SECRET_KEY = "test-secret-key"
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
