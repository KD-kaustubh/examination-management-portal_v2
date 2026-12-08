from helpers import PASSWORD, find_user, login

from app import create_app
from backend.cache import MemoryStore
from backend.models import User, db
from config import TestConfig


def register(client, **overrides):
    payload = {
        "name": "New Student",
        "email": "new@example.com",
        "password": "long-enough",
        "confirm_password": "long-enough",
    }
    payload.update(overrides)
    return client.post("/api/auth/register", json=payload)


def test_health_and_spa_entry_point(client):
    assert client.get("/health").get_json() == {"status": "ok"}
    page = client.get("/").get_data(as_text=True)
    assert 'id="app"' in page and "vue" in page.lower()


def test_student_can_register_and_log_in(app, client):
    response = register(client, email="New@Example.com ")
    assert response.status_code == 201
    user = find_user(app, "new@example.com")
    assert user.role == "student"
    assert login(client, "new@example.com", "long-enough")["Authorization"].startswith("Bearer ")


def test_registration_always_creates_a_student(app, client):
    # There is no way to self-register as examiner or admin.
    assert register(client, role="admin").status_code == 201
    assert find_user(app, "new@example.com").role == "student"


def test_registration_validation(client):
    response = register(client, email="not-an-email", password="short", confirm_password="other", name="")
    assert response.status_code == 400
    errors = response.get_json()["errors"]
    assert set(errors) >= {"email", "password", "confirm_password", "name"}


def test_duplicate_email_rejected(client, users):
    response = register(client, email="student@example.com")
    assert response.status_code == 409
    assert "already exists" in response.get_json()["errors"]["email"]


def test_login_with_wrong_password_is_generic(client, users):
    response = client.post("/api/auth/login", json={"email": "student@example.com", "password": "nope"})
    assert response.status_code == 401
    assert response.get_json()["error"] == "Invalid email or password."
    unknown = client.post("/api/auth/login", json={"email": "ghost@example.com", "password": "nope"})
    assert unknown.get_json()["error"] == "Invalid email or password."


def test_login_returns_user_and_role(client, users):
    response = client.post("/api/auth/login", json={"email": "admin@example.com", "password": PASSWORD})
    data = response.get_json()
    assert data["user"]["role"] == "admin"
    assert "password_hash" not in data["user"]


def test_api_requires_token(client, users):
    response = client.get("/api/admin/stats")
    assert response.status_code == 401
    assert response.get_json()["error"] == "Please log in to continue."


def test_roles_are_enforced(client, student_h, examiner_h):
    assert client.get("/api/admin/stats", headers=student_h).status_code == 403
    assert client.get("/api/examiner/dashboard", headers=student_h).status_code == 403
    assert client.get("/api/student/dashboard", headers=examiner_h).status_code == 403
    assert client.get("/api/examiner/dashboard", headers=examiner_h).status_code == 200


def test_deactivated_user_cannot_log_in_or_use_old_token(app, client, users, student_h):
    with app.app_context():
        db.session.get(User, users["student"]).is_active = False
        db.session.commit()
    assert client.get("/api/auth/me", headers=student_h).status_code == 401
    response = client.post("/api/auth/login", json={"email": "student@example.com", "password": PASSWORD})
    assert response.status_code == 403
    assert "deactivated" in response.get_json()["error"]


def test_logout_revokes_token(client, student_h):
    assert client.post("/api/auth/logout", headers=student_h).status_code == 200
    response = client.get("/api/auth/me", headers=student_h)
    assert response.status_code == 401
    assert "logged out" in response.get_json()["error"]


def test_tampered_token_rejected(client, student_h):
    bad = {"Authorization": student_h["Authorization"][:-3] + "abc"}
    assert client.get("/api/auth/me", headers=bad).status_code == 401


def test_profile_update_and_password_change(app, client, student_h):
    response = client.put("/api/auth/me", headers=student_h, json={"name": "Renamed", "phone": "98765 43210"})
    assert response.status_code == 200
    assert response.get_json()["user"]["name"] == "Renamed"
    assert response.get_json()["user"]["phone"] == "9876543210"

    wrong = client.put("/api/auth/me", headers=student_h,
                       json={"name": "Renamed", "current_password": "bad", "new_password": "another-pass"})
    assert "current_password" in wrong.get_json()["errors"]

    ok = client.put("/api/auth/me", headers=student_h,
                    json={"name": "Renamed", "current_password": PASSWORD, "new_password": "another-pass",
                          "confirm_new_password": "another-pass"})
    assert ok.status_code == 200
    assert find_user(app, "student@example.com").check_password("another-pass")


def test_unknown_api_url_is_json(client):
    response = client.get("/api/does-not-exist")
    assert response.status_code == 404
    assert "error" in response.get_json()


def test_password_changes_need_matching_confirmation(client, admin_h, student_h):
    response = client.put("/api/auth/me", headers=student_h, json={
        "name": "Stu", "current_password": PASSWORD, "new_password": "another-pass", "confirm_new_password": "different",
    })
    assert response.get_json()["errors"]["confirm_new_password"] == "Passwords must match."
    response = client.post("/api/admin/examiners", headers=admin_h, json={
        "name": "Dr X", "email": "drx@example.com", "password": "examiner-pass", "confirm_password": "nope",
    })
    assert response.get_json()["errors"]["confirm_password"] == "Passwords must match."


def test_phone_must_be_ten_unique_digits(client, student_h, student2_h):
    for bad in ("12345", "+91 98765 43210", "98765-4321x"):
        response = client.put("/api/auth/me", headers=student_h, json={"name": "Stu", "phone": bad})
        assert response.get_json()["errors"]["phone"] == "Enter a 10-digit phone number."
    assert client.put("/api/auth/me", headers=student_h, json={"name": "Stu", "phone": "98765-43210"}).status_code == 200
    # Saving your own number again is fine; someone else's is not.
    assert client.put("/api/auth/me", headers=student_h, json={"name": "Stu", "phone": "9876543210"}).status_code == 200
    taken = client.put("/api/auth/me", headers=student2_h, json={"name": "Other", "phone": "9876543210"})
    assert taken.status_code == 409
    assert "already used" in taken.get_json()["errors"]["phone"]
    assert register(client, phone="98765 43210").status_code == 409


def test_logout_survives_a_redis_restart(app, client, student_h):
    client.post("/api/auth/logout", headers=student_h)
    app.extensions["emp_cache"].store = MemoryStore()  # Redis restarted: every key is gone
    assert client.get("/api/auth/me", headers=student_h).status_code == 401


def test_password_change_ends_other_sessions(client, student_h):
    other_device = login(client, "student@example.com")
    response = client.put("/api/auth/me", headers=student_h, json={
        "name": "Stu", "current_password": PASSWORD, "new_password": "another-pass",
        "confirm_new_password": "another-pass",
    })
    fresh = {"Authorization": f"Bearer {response.get_json()['access_token']}"}
    stale = client.get("/api/auth/me", headers=other_device)
    assert stale.status_code == 401 and "password was changed" in stale.get_json()["error"]
    assert client.get("/api/auth/me", headers=student_h).status_code == 401
    assert client.get("/api/auth/me", headers=fresh).status_code == 200


def test_login_is_blocked_after_five_failures(client, users):
    for _ in range(5):
        assert client.post("/api/auth/login", json={"email": "student@example.com", "password": "wrong"}).status_code == 401
    blocked = client.post("/api/auth/login", json={"email": "student@example.com", "password": PASSWORD})
    assert blocked.status_code == 429 and "Too many" in blocked.get_json()["error"]
    # Another account is not affected.
    assert client.post("/api/auth/login", json={"email": "student2@example.com", "password": PASSWORD}).status_code == 200


def test_failed_logins_behind_a_proxy_do_not_lock_out_other_clients(monkeypatch):
    # When deployed, every request arrives through the host's proxy; the limit must key on the real client.
    monkeypatch.setattr(TestConfig, "CLIENT_IP_HEADER", "True-Client-IP")
    app = create_app(TestConfig)
    with app.app_context():
        db.session.add(User(name="Stu", email="student@example.com", password=PASSWORD, role="student"))
        db.session.commit()
    client = app.test_client()
    attacker = {"True-Client-IP": "203.0.113.5"}
    for _ in range(5):
        client.post("/api/auth/login", headers=attacker, json={"email": "student@example.com", "password": "wrong"})
    blocked = client.post("/api/auth/login", headers=attacker, json={"email": "student@example.com", "password": PASSWORD})
    assert blocked.status_code == 429
    owner = {"True-Client-IP": "198.51.100.7"}
    assert client.post("/api/auth/login", headers=owner, json={"email": "student@example.com", "password": PASSWORD}).status_code == 200


def test_successful_login_resets_the_failure_count(client, users):
    for _ in range(4):
        client.post("/api/auth/login", json={"email": "student@example.com", "password": "wrong"})
    login(client, "student@example.com")
    for _ in range(4):
        assert client.post("/api/auth/login", json={"email": "student@example.com", "password": "wrong"}).status_code == 401
    login(client, "student@example.com")
