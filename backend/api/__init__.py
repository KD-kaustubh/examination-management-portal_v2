"""The JSON API, mounted at /api.

Every error is returned as {"error": message, "errors": {field: message}}.
"""

from flask import Blueprint, jsonify, request
from werkzeug.exceptions import HTTPException

from backend.utils import MAX_ID, ApiError

api = Blueprint("api", __name__, url_prefix="/api")


@api.errorhandler(ApiError)
def _api_error(exc):
    body = {"error": exc.message}
    if exc.errors:
        body["errors"] = exc.errors
    return jsonify(body), exc.status


@api.errorhandler(HTTPException)
def _http_error(exc):
    return jsonify(error=exc.description), exc.code


# Nested once at import time: a blueprint cannot change after it is first
# registered, and create_app() runs many times in the tests.
from backend.api.admin import admin_api  # noqa: E402
from backend.api.auth import auth_api  # noqa: E402
from backend.api.examiner import examiner_api  # noqa: E402
from backend.api.student import student_api  # noqa: E402

api.register_blueprint(auth_api, url_prefix="/auth")
api.register_blueprint(admin_api, url_prefix="/admin")
api.register_blueprint(examiner_api, url_prefix="/examiner")
api.register_blueprint(student_api, url_prefix="/student")


def register_api(app):
    app.register_blueprint(api)

    # Routing errors (unknown URL, wrong method) happen before a blueprint is
    # chosen, so /api ones are turned into JSON here.
    @app.errorhandler(HTTPException)
    def _routing_error(exc):
        if request.path.startswith("/api/"):
            return jsonify(error=exc.description), exc.code
        return exc

    # <int:id> URLs accept any length, but no id column can hold a huge number:
    # SQLite overflows and Postgres refuses it, so answer 404 before querying.
    @app.before_request
    def _huge_id():
        if request.path.startswith("/api/") and any(
            isinstance(v, int) and v > MAX_ID for v in (request.view_args or {}).values()
        ):
            return jsonify(error="Not found."), 404
