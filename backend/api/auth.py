"""Login, student registration, profile and logout."""

from flask import Blueprint, current_app, jsonify, request
from flask_jwt_extended import create_access_token, current_user, get_jwt
from sqlalchemy.exc import IntegrityError

from backend.api.serializers import user_json
from backend.auth import login_block_reason, revoke_token, role_required
from backend.cache import get_cache
from backend.models import ROLE_STUDENT, User, db
from backend.utils import ApiError, Payload, field_error, phone_taken

auth_api = Blueprint("auth", __name__)

MIN_PASSWORD = 8
MAX_PASSWORD = 128
# Failed logins allowed per email and address before a pause (fails open if Redis is down).
LOGIN_ATTEMPTS = 5
LOGIN_PAUSE_SECONDS = 15 * 60


def read_profile(payload):
    return {
        "name": payload.text("name", required=True, max_len=120),
        "phone": payload.phone(),
        "department": payload.text("department", max_len=120),
    }


def read_new_password(payload, name="password", confirm="confirm_password"):
    password = payload.data.get(name) or ""
    if not isinstance(password, str) or not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        payload.error(name, f"Use {MIN_PASSWORD}-{MAX_PASSWORD} characters.")
    if payload.data.get(confirm) != password:
        payload.error(confirm, "Passwords must match.")
    return password


@auth_api.post("/register")
def register():
    """Students register themselves; Admin and examiner accounts cannot be created here."""
    payload = Payload(request.get_json(silent=True))
    fields = read_profile(payload)
    email = payload.email("email")
    password = read_new_password(payload)
    payload.raise_if_errors()

    if User.query.filter_by(email=email).first() is not None:
        raise field_error("email", "An account with this email already exists.", 409)
    if phone_taken(fields["phone"]):
        raise field_error("phone", "This phone number is already used by another account.", 409)
    user = User(email=email, password=password, role=ROLE_STUDENT, **fields)
    try:
        db.session.add(user)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise field_error("email", "An account with this email already exists.", 409)
    return jsonify(message="Registration successful. Please log in.", user=user_json(user)), 201


@auth_api.post("/login")
def login():
    payload = Payload(request.get_json(silent=True))
    email = (payload.text("email", required=True) or "").lower()
    password = payload.data.get("password") or ""
    if not password:
        payload.error("password", "This field is required.")
    payload.raise_if_errors()

    cache = get_cache()
    # Behind a proxy remote_addr is the proxy, shared by every client.
    header = current_app.config["CLIENT_IP_HEADER"]
    client = (header and request.headers.get(header)) or request.remote_addr
    attempts_key = f"emp:login:{email}:{client}"
    if int(cache.call("get", attempts_key) or 0) >= LOGIN_ATTEMPTS:
        raise ApiError(f"Too many failed attempts. Try again in {LOGIN_PAUSE_SECONDS // 60} minutes.", 429)
    user = User.query.filter_by(email=email).first()
    if user is None or not user.check_password(password):
        cache.count(attempts_key, LOGIN_PAUSE_SECONDS)
        # Same message for both cases so the API does not reveal which emails exist.
        raise ApiError("Invalid email or password.", 401)
    cache.delete(attempts_key)
    reason = login_block_reason(user)
    if reason:
        raise ApiError(reason, 403)
    token = create_access_token(identity=user)
    return jsonify(access_token=token, user=user_json(user))


@auth_api.get("/me")
@role_required()
def me():
    return jsonify(user=user_json(current_user))


@auth_api.put("/me")
@role_required()
def update_me():
    payload = Payload(request.get_json(silent=True))
    fields = read_profile(payload)
    new_password = None
    if payload.data.get("new_password"):
        if not current_user.check_password(payload.data.get("current_password") or ""):
            payload.error("current_password", "Your current password is incorrect.")
        new_password = read_new_password(payload, "new_password", "confirm_new_password")
    payload.raise_if_errors()
    if phone_taken(fields["phone"], exclude_user_id=current_user.id):
        raise field_error("phone", "This phone number is already used by another account.", 409)

    for name, value in fields.items():
        setattr(current_user, name, value)
    if new_password:
        current_user.set_password(new_password)
    db.session.commit()
    body = {"message": "Profile updated.", "user": user_json(current_user)}
    if new_password:
        # The old token (and every other session) stopped working; this one replaces it.
        body["access_token"] = create_access_token(identity=current_user)
    return jsonify(body)


@auth_api.post("/logout")
@role_required()
def logout():
    revoke_token(get_jwt())
    return jsonify(message="You have been logged out.")
