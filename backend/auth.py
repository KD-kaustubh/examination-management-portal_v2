"""JWT authentication and role-based access control.

Tokens carry the user id as identity and the role as a claim. The user is
loaded from the database on every request, so a deactivated account loses
access immediately even with an unexpired token.
"""

import hashlib
from datetime import datetime, timezone
from functools import wraps

from flask import jsonify
from flask_jwt_extended import JWTManager, current_user, verify_jwt_in_request

from backend.models import RevokedToken, User, db, utcnow

jwt = JWTManager()


@jwt.user_identity_loader
def _identity(user):
    return str(user.id)


def password_fingerprint(user):
    """Changes whenever the password does, so older tokens stop working."""
    return hashlib.sha256(user.password_hash.encode()).hexdigest()[:16]


@jwt.additional_claims_loader
def _claims(user):
    return {"role": user.role, "name": user.name, "pwd": password_fingerprint(user)}


@jwt.user_lookup_loader
def _load_user(_header, payload):
    try:
        return db.session.get(User, int(payload["sub"]))
    except (TypeError, ValueError):
        return None


@jwt.token_in_blocklist_loader
def _revoked(_header, payload):
    return db.session.get(RevokedToken, payload["jti"]) is not None


@jwt.token_verification_loader
def _password_unchanged(header, payload):
    user = _load_user(header, payload)
    return user is None or payload.get("pwd") == password_fingerprint(user)


def revoke_token(payload):
    """Log a token out; expired rows are cleared on the way."""
    expires_at = datetime.fromtimestamp(payload["exp"], timezone.utc).replace(tzinfo=None)
    RevokedToken.query.filter(RevokedToken.expires_at < utcnow()).delete()
    db.session.merge(RevokedToken(jti=payload["jti"], expires_at=expires_at))
    db.session.commit()


def _unauthorized(message):
    return jsonify(error=message), 401


@jwt.unauthorized_loader
def _missing_token(reason):
    return _unauthorized("Please log in to continue.")


@jwt.invalid_token_loader
def _bad_token(reason):
    return _unauthorized("Your session is invalid. Please log in again.")


@jwt.expired_token_loader
def _expired(_header, _payload):
    return _unauthorized("Your session has expired. Please log in again.")


@jwt.token_verification_failed_loader
def _password_changed(_header, _payload):
    return _unauthorized("Your password was changed. Please log in again.")


@jwt.revoked_token_loader
def _revoked_response(_header, _payload):
    return _unauthorized("You have logged out. Please log in again.")


@jwt.user_lookup_error_loader
def _unknown_user(_header, _payload):
    return _unauthorized("Your account no longer exists.")


def login_block_reason(user):
    """Return why this account may not log in, or None if it may."""
    if not user.is_active:
        return "This account has been deactivated. Contact the Admin."
    return None


def role_required(*roles):
    """Allow the view only for active users with one of the given roles."""

    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            verify_jwt_in_request()
            reason = login_block_reason(current_user)
            if reason:
                return _unauthorized(reason)
            if roles and current_user.role not in roles:
                return jsonify(error="You do not have access to this page."), 403
            return view(*args, **kwargs)

        return wrapped

    return decorator
