# Examination Management Portal (EMP)

Role-based Examination Management Portal built using Flask, Jinja2, Bootstrap
and SQLite.

## Project structure

```
app/
  __init__.py      application factory (create_app)
  extensions.py    SQLAlchemy and LoginManager instances
  models.py        database models (added in later milestones)
  routes.py        routes (currently only /health)
  templates/       Jinja2 templates
  static/css/      stylesheets
tests/             pytest tests
instance/          local SQLite database (created automatically, not tracked)
config.py          configuration classes
run.py             entry point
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

## Running tests

```
python -m pytest
```

## Running the app

```
flask --app run run
```

or

```
python run.py
```

Then open http://127.0.0.1:5000/health, which should return `{"status": "ok"}`.

The SQLite database file is created automatically at `instance/emp.sqlite3`
when the app starts.

## License

MIT, see [LICENSE](LICENSE).
