# Examination Management Portal (EMP)

Role-based Examination Management Portal built using Flask, Jinja2, Bootstrap
and SQLite.

## Project structure

```
app.py             creates the Flask app (create_app), Flask-Login setup, entry point
config.py          configuration classes
backend/
  models.py        SQLAlchemy models, relationships and integrity checks
  controllers.py   routes (currently only /health)
  db_init.py       table creation, initial Admin seeding, `flask init-db`
templates/         Jinja2 templates
static/styles/     stylesheets
tests/             pytest tests
instance/          local SQLite database (created automatically, not tracked)
```

## Setup (Windows)

```powershell
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

On macOS/Linux use `source venv/bin/activate` and `cp .env.example .env`.

Edit `.env` and set your own `SECRET_KEY`.

## Initializing the database

Set `ADMIN_EMAIL` and `ADMIN_PASSWORD` (and optionally `ADMIN_NAME`) in `.env`,
then run:

```
flask init-db
```

This creates any missing tables in `instance/emp.sqlite3` and creates the
initial Admin account if no Admin exists yet. It is safe to run again: existing
data is never dropped and an existing Admin's password is never changed. Admin
accounts cannot be created any other way.

Datetimes are stored as naive UTC values.

## Running tests

```
python -m pytest
```

## Running the app

```
flask run
```

or

```
python app.py
```

Then open http://127.0.0.1:5000/health, which should return `{"status": "ok"}`.

The SQLite tables are created automatically at `instance/emp.sqlite3` when the
app starts; the Admin account is only created by `init-db`.

## License

MIT, see [LICENSE](LICENSE).
