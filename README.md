# Examination Management Portal (EMP)

Role-based Examination Management Portal built using Flask, Jinja2, Bootstrap
and SQLite.

## Project structure

```
app.py             creates the Flask app (create_app), Flask-Login setup, entry point
config.py          configuration classes
backend/
  models.py        SQLAlchemy models, relationships and integrity checks
  controllers.py   routes, forms and the role_required decorator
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

Edit `.env` and set your own `SECRET_KEY`. Keep real secrets and passwords only
in `.env` or environment variables; `.env` is ignored by Git.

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

Datetimes are stored as naive UTC values. Exam windows are typed and shown in
local time, set by `TIMEZONE_OFFSET_MINUTES` / `TIMEZONE_NAME` (default IST, +330).
Examiner slot dates and times are stored as local (IST) wall-clock values and
are not converted to UTC.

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

Then open http://127.0.0.1:5000/ to reach the login page. `/health` returns
`{"status": "ok"}`.

The SQLite tables are created automatically at `instance/emp.sqlite3` when the
app starts; the Admin account is only created by `init-db`.

## Accounts and access

| Page | Who can use it |
|---|---|
| `/register` | Visitors. Choose Student or Examiner; Admin is never offered or accepted. |
| `/login` | Any registered, active user |
| `/admin/dashboard` | Admin only |
| `/examiner/dashboard` | Approved examiners only |
| `/student/dashboard` | Students only |
| `/examiner/examinations/<id>/slots` | Approved examiners assigned to that examination |

- Students can log in straight after registering.
- Examiners start as **pending** and cannot log in until the Admin approves
  them. Rejected or deactivated accounts cannot log in either.
- The only Admin is the one created by `flask init-db`.

**Demo:** run `flask init-db`, log in with your `ADMIN_EMAIL`, then register a
student in a private window and log in as them. Admin approval of examiners is
added in a later milestone.

### Security in brief

- Passwords are stored as salted scrypt hashes, never as plain text.
- Every POST form (including logout) carries a Flask-WTF CSRF token; requests
  without a valid token are rejected with HTTP 400.
- Each dashboard is protected on the server by `role_required`, which checks
  the login, the user's role and examiner approval on every request. Hiding
  links is not relied on. Wrong-role access returns HTTP 403.
- After login, a `next` URL is followed only if it is a path on this site.

## License

MIT, see [LICENSE](LICENSE).
