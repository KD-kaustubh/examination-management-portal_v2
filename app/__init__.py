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

    from app.commands import init_db_command
    from app.db_init import create_tables
    from app.routes import main

    app.register_blueprint(main)
    app.cli.add_command(init_db_command)

    # Only creates missing tables; never drops data. Admin seeding is done
    # explicitly with `flask init-db`.
    with app.app_context():
        create_tables()

    return app
