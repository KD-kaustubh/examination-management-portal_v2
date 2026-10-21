import os

from flask import Flask

from app.extensions import db, login_manager
from config import Config


def create_app(config_class=Config):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(config_class)

    os.makedirs(app.instance_path, exist_ok=True)
    if not app.config.get("SQLALCHEMY_DATABASE_URI"):
        db_path = os.path.join(app.instance_path, app.config["DATABASE_FILENAME"])
        app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{db_path}"

    db.init_app(app)
    login_manager.init_app(app)

    from app import models  # noqa: F401
    from app.routes import main

    app.register_blueprint(main)

    with app.app_context():
        db.create_all()

    return app
