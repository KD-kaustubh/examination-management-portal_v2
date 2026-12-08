import os

from flask import Flask, jsonify, render_template, send_from_directory
from werkzeug.middleware.proxy_fix import ProxyFix

from backend.api import register_api
from backend.auth import jwt
from backend.cache import init_cache
from backend.celery_app import celery_init_app
from backend.db_init import create_tables, ensure_admin, init_db_command, run_job_command
from backend.models import db
from config import DEV_SECRET_KEY, Config


def create_app(config_class=Config):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(config_class)
    # The default key is public (it is in the repo), so anyone could sign an Admin token with it.
    if not (app.debug or app.testing) and DEV_SECRET_KEY in (app.config["SECRET_KEY"], app.config["JWT_SECRET_KEY"]):
        raise RuntimeError("Set SECRET_KEY and JWT_SECRET_KEY in .env (or turn on FLASK_DEBUG for local development).")

    # Behind a proxy, take the client address from X-Forwarded-For (the login limit is per client).
    if app.config["PROXY_FIX_HOPS"]:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=app.config["PROXY_FIX_HOPS"])

    os.makedirs(app.instance_path, exist_ok=True)
    if not app.config.get("SQLALCHEMY_DATABASE_URI"):
        db_path = os.path.join(app.instance_path, app.config["DATABASE_FILENAME"])
        app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{db_path}"

    db.init_app(app)
    jwt.init_app(app)
    init_cache(app)
    celery_init_app(app)
    register_api(app)

    @app.get("/health")
    def health():
        return jsonify(status="ok")

    # The only Jinja page: it loads the Vue app, which handles every screen.
    @app.get("/")
    def index():
        return render_template("index.html", timezone=app.config["TIMEZONE_NAME"])

    # Served from the root so the service worker may control the whole site.
    @app.get("/sw.js")
    def service_worker():
        response = send_from_directory(app.static_folder, "sw.js", mimetype="application/javascript")
        response.headers["Cache-Control"] = "no-cache"
        return response

    for command in (init_db_command, run_job_command):
        app.cli.add_command(command)

    # Only creates missing tables; never drops data. The single Admin is then
    # created from .env if it does not exist yet (`flask init-db` does the same).
    with app.app_context():
        create_tables()
        if app.config["AUTO_CREATE_ADMIN"]:
            ensure_admin()

    return app


if __name__ == "__main__":
    create_app().run(debug=True)
