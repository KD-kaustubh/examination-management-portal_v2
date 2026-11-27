import pytest

from app import create_app
from backend.db_init import InitializationError, ensure_admin, init_db
from backend.models import User
from config import DEV_SECRET_KEY, TestConfig


@pytest.fixture
def admin_env(monkeypatch):
    monkeypatch.setenv("ADMIN_EMAIL", "Admin@Example.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "initial-admin-pw")
    monkeypatch.setenv("ADMIN_NAME", "Portal Admin")


def test_creates_admin_with_hashed_password(db, admin_env):
    admin, created = init_db()

    assert created is True
    assert admin.role == "admin"
    assert admin.email == "admin@example.com"
    assert admin.password_hash != "initial-admin-pw"
    assert admin.check_password("initial-admin-pw")


def test_is_idempotent_and_never_resets_password(db, admin_env, monkeypatch):
    first, _ = init_db()
    original_hash = first.password_hash

    monkeypatch.setenv("ADMIN_PASSWORD", "a-different-password")
    second, created = init_db()

    assert created is False
    assert second.id == first.id
    assert second.password_hash == original_hash
    assert User.query.filter_by(role="admin").count() == 1


def test_fails_clearly_without_credentials(db, monkeypatch):
    monkeypatch.delenv("ADMIN_EMAIL", raising=False)
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)

    with pytest.raises(InitializationError, match="ADMIN_EMAIL"):
        init_db()
    assert User.query.count() == 0


def test_rejects_short_password(db, admin_env, monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "short")
    with pytest.raises(InitializationError, match="at least"):
        init_db()


def test_does_not_promote_existing_non_admin(db, admin_env):
    db.session.add(User(name="S", email="admin@example.com", password="pw123456", role="student"))
    db.session.commit()

    with pytest.raises(InitializationError, match="refusing"):
        init_db()
    assert User.query.filter_by(role="admin").count() == 0


def test_cli_command(app, admin_env):
    result = app.test_cli_runner().invoke(args=["init-db"])
    assert result.exit_code == 0
    assert "Created Admin account admin@example.com" in result.output

    result = app.test_cli_runner().invoke(args=["init-db"])
    assert "left unchanged" in result.output


def test_cli_command_reports_missing_credentials(app, monkeypatch):
    monkeypatch.delenv("ADMIN_EMAIL", raising=False)
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)

    result = app.test_cli_runner().invoke(args=["init-db"])
    assert result.exit_code != 0
    assert "ADMIN_EMAIL" in result.output


class AutoAdminConfig(TestConfig):
    AUTO_CREATE_ADMIN = True


def test_admin_created_on_startup_once(admin_env):
    app = create_app(AutoAdminConfig)
    with app.app_context():
        # A fresh in-memory database gets the Admin as soon as the app starts...
        assert [u.email for u in User.query.filter_by(role="admin")] == ["admin@example.com"]
        # ...and starting again (as every Flask/Celery process does) never adds another.
        ensure_admin()
        assert User.query.filter_by(role="admin").count() == 1


def test_startup_without_credentials_still_works(monkeypatch):
    monkeypatch.delenv("ADMIN_EMAIL", raising=False)
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    app = create_app(AutoAdminConfig)
    with app.app_context():
        assert User.query.count() == 0


def test_only_one_admin_can_exist(db, admin_env):
    init_db()
    db.session.add(User(name="Second", email="second@example.com", password="pw123456", role="admin"))
    with pytest.raises(ValueError, match="Only one Admin"):
        db.session.commit()


def test_refuses_the_known_secret_key_outside_debug():
    class Production(TestConfig):
        TESTING = False
        DEBUG = False
        SECRET_KEY = JWT_SECRET_KEY = DEV_SECRET_KEY

    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app(Production)
