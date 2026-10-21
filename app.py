import os

from flask import Flask
from flask_login import LoginManager
from flask_wtf import CSRFProtect

from backend.controllers import main
from backend.db_init import create_tables, init_db_command
from backend.models import User, db
from config import Config

login_manager = LoginManager()
login_manager.login_view = "main.login"
login_manager.login_message = "Please log in to access that page."
login_manager.login_message_category = "warning"

# Checks the CSRF token on every POST, including forms that are not FlaskForms.
csrf = CSRFProtect()


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


def create_app(config_class=Config):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(config_class)

    os.makedirs(app.instance_path, exist_ok=True)
    if not app.config.get("SQLALCHEMY_DATABASE_URI"):
        db_path = os.path.join(app.instance_path, app.config["DATABASE_FILENAME"])
        app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{db_path}"

    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)

    app.register_blueprint(main)
    app.cli.add_command(init_db_command)

    # Only creates missing tables; never drops data. Admin seeding is done
    # explicitly with `flask init-db`.
    with app.app_context():
        create_tables()

    return app


if __name__ == "__main__":
    create_app().run(debug=True)
