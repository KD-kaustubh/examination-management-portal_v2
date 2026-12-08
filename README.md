# Examination Management Portal (EMP) – V2

A role-based web application for running slot-based examinations such as
vivas, practicals and project demos. The **Admin** sets up courses,
examinations, timelines and marking rubrics and adds examiners. **Examiners**
publish time slots and evaluate the students who book them. **Students**
register, book one slot per examination, and see their results and feedback
once the Admin publishes them.

V2 is a single-page application: a **Flask JSON API** (JWT auth) with a
**Vue 3** frontend, **Redis** caching and **Celery** background jobs.

**Live demo:** <https://emp-portal-1i4w.onrender.com> (free hosting: the first
visit after a quiet spell can take about a minute while the app wakes up).

## Technology stack

| Area | Technology |
|---|---|
| API | Flask 3.1, Flask-JWT-Extended (token auth, role claim) |
| Database | SQLite through Flask-SQLAlchemy (tables created from the models) |
| UI | Vue 3 + Vue Router 4 (CDN, no build step), Bootstrap 5.3, Chart.js 4; Crimson Pro and Atkinson Hyperlegible (Google Fonts) |
| Entry point | One Jinja2 template (`templates/index.html`) that loads the Vue app |
| Caching | Redis (redis-py), with TTLs and invalidation on writes |
| Batch jobs | Celery 5 with Redis as broker and result backend, Celery beat for schedules |
| Email | Python `smtplib` → MailHog/Mailpit locally |
| Tests | pytest (in-memory SQLite, in-process cache, eager Celery) |

Exact versions are pinned in `requirements.txt`.

## Features

### Admin (created programmatically, cannot register)
- Dashboard with totals (courses, examinations, students, examiners, slots,
  bookings, pending evaluations, published results) and Chart.js analytics:
  bookings per day, booking status, popular examinations, examiner workload.
- Courses: create, edit, archive/restore, delete (only when unused).
- Examinations: create and edit (type, duration, maximum marks, instructions,
  slot-creation and booking windows) and move them through
  **Draft → Slot Creation → Booking Open → Closed → Completed**, opening and
  closing examiner slot creation and student booking. Opening a stage starts
  its window now and closing it ends the window now, so dates always match.
- Rubrics: criteria with maximum marks and weightage (must total 100%); a new
  examination starts with an "Overall performance" criterion at 100%; locked
  once marking starts.
- Examiners: add (initial password entered twice), edit, deactivate, assign to
  and unassign from examinations. Each examiner gets a permanent proctor ID
  (`P` + 3 digits).
- Students: list, search, view history, deactivate, and **import from CSV**
  (name, email, phone, department; all rows or none). Each imported student
  is emailed a temporary password.
- All slots and all bookings, with search and filters.
- Exceptional changes: move a slot to a new date/time even after students
  booked it, **reassign a slot to another examiner**, **reschedule a student's
  booking** to any slot (and examiner) of the same examination, cancel a
  booking. Affected students are emailed.
- Evaluation progress per examination with marks statistics (average, highest,
  lowest, absent) and **result publication** (students are emailed).
- Global search across students, examiners, examinations and bookings; every
  list also filters as you type.
- Preview the monthly report (Print / Save as PDF), email it on demand, and
  send reminders now.
- **Activity log** of every change the Admin makes (who, what, when), with
  search and an action filter.

### Examiner (account created by the Admin)
- Dashboard: assigned examinations, created slots, booked students, pending
  evaluations, upcoming slots.
- Create slots (date, start/end time, capacity, optional meeting link and
  notes) only while slot creation is open, one at a time or by **splitting a
  time range** into up to 48 slots (all or nothing); edit or remove them before
  booking begins. Slots must fit the examination duration, must not overlap and
  must start after booking opens.
- See the students booked into their own slots.
- Evaluate with the rubric: save drafts, then submit (the weighted total is
  computed on the server), or **mark a student absent** (0 for every criterion);
  mark a slot, or their whole part of an examination, as completed.

### Student (self-registration)
- Dashboard: available examinations and slots, upcoming bookings, latest
  results, and **Export history (CSV)**.
- Browse, search and filter examinations; book a slot while booking is open.
- One active booking per examination; overbooking is impossible and a slot
  becomes **Full** at capacity.
- Cancel before the booking deadline; full booking history is kept.
- **Waitlist** for full slots: when a seat frees up (cancellation, reschedule
  or more capacity) the first waiting student is booked automatically and
  emailed, while booking is open.
- Booking emails carry a **calendar invite** (`.ics`) that adds, moves or
  cancels the slot in the student's calendar.
- Published results with per-criterion breakdown, examiner feedback and a
  printable scorecard page (Print → Save as PDF), plus a chart of their
  marks against the class average.
- Examiners appear to students only by their proctor ID (pages, emails, CSV).
- Edit profile and change password (phone: optional, 10 digits, unique).

### Look and feel
- Styled after exam-office materials: blue-black ink on ruled answer-sheet
  paper, with the examiner's red pen kept for one stamp. Login is a hall
  ticket, and a student's booked slots appear as hall tickets stamped with the
  examiner's proctor ID.
- Light and dark themes (button in the navbar), following the system setting
  until changed; charts and printouts follow along (printouts always on white).
- Animations are turned off for anyone with reduced motion set in their system.

### Security
- After 5 failed logins for the same email from the same address, login is
  paused for 15 minutes (counter in Redis).
- The app refuses to start without a real `SECRET_KEY` unless debug mode is on.

### Background jobs (Celery)
| Job | Trigger | What it does |
|---|---|---|
| Daily reminder | beat, every day at `REMINDER_HOUR:REMINDER_MINUTE` | Emails students booked for today/tomorrow: examination, date and time, examiner, instructions, meeting link. Sent once per booking per day. |
| Monthly report | beat, 08:00 on the 1st | HTML report for last month (examinations conducted, students evaluated, completed bookings, pending evaluations, most active examiners, per-examination averages), emailed to the Admin and saved in `instance/reports/`. |
| CSV export | Student clicks *Export history* | Builds the CSV (Student ID, examination, course, date, examiner, marks, booking status) in `instance/exports/`; the page polls and shows a toast with a download button, and the CSV is emailed as an alert. |
| Notifications | API actions | Booking confirmed/cancelled/rescheduled, slot changed, results published. |

If Redis or the worker is down, the portal keeps working: caching is skipped
and notifications are dropped after a 1-second check, so bookings are never
blocked.

### Redis caching
Cached with TTLs: the student examination catalogue and examination details
(60 s), each examination's bookable slot schedule (60 s), rubrics (300 s) and
admin statistics/charts (60 s). Every write that changes an examination,
its slots, bookings or rubric deletes the related keys. Seat counts used for
booking decisions are always read from the database.

Logged-out tokens are kept in SQLite (`revoked_tokens`), not Redis, so a
Redis restart cannot log anyone back in. Changing a password ends every
other session of that account.

## Project structure

```
app.py                  create_app(): db, JWT, cache, Celery, API blueprints, SPA entry, /sw.js
config.py               Config and TestConfig (all settings from .env)
celery_worker.py        Celery entry point (worker and beat)
backend/
  models.py             SQLAlchemy models, constraints and integrity checks
  db_init.py            create tables, seed the single Admin, `run-job`
  auth.py               JWT setup, role_required, logout list (SQLite)
  cache.py              Redis cache helpers
  celery_app.py         Celery configuration and beat schedule
  tasks.py              Celery jobs (reminders, monthly report, CSV export, emails)
  mailer.py             smtplib email sending
  utils.py              validation (Payload), time zone helpers, ApiError
  services/             business rules: windows, slots, bookings, evaluations
  api/                  JSON API: auth, admin, examiner, student, serializers
templates/
  index.html            the only UI template: loads Vue, Bootstrap, Chart.js
  email/                email templates (reminder, monthly report, notices)
static/
  js/                   Vue app: app.js, router.js, api.js, store.js, components.js, views/
  css/app.css           theme on top of Bootstrap (ink and paper, light/dark, hall tickets)
  manifest.webmanifest, sw.js, icons/   installable app (add to desktop / home screen)
tests/                  pytest suite
docs/
  api.yaml              OpenAPI 3 description of every /api endpoint
  diagrams/             architecture and ER diagrams (HTML + PNG)
```

## Setup (Windows)

### 1. Python environment

```powershell
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Edit `.env`: set `SECRET_KEY`, `JWT_SECRET_KEY`, `ADMIN_EMAIL` and
`ADMIN_PASSWORD` at least.

> If `venv` was copied from another project, recreate it: the `flask.exe` and
> `celery.exe` launchers inside a copied venv still point to the old folder.
> `python -m flask …` and `python -m celery …` always work.

### 2. Redis (in WSL)

```bash
# inside Ubuntu (WSL)
sudo apt update && sudo apt install -y redis-server
sudo service redis-server start
redis-cli ping            # PONG
```

WSL forwards `127.0.0.1:6379` to Windows, so Flask and Celery on Windows
connect to it directly. If WSL has been idle it may shut down; run
`wsl -d Ubuntu -e redis-cli ping` (or open a WSL terminal) to wake it up.

### 3. Mail catcher (for demos)

Run **MailHog** or **Mailpit** (single executable, download from their GitHub
releases). Both accept SMTP on `localhost:1025`; open the inbox at
<http://localhost:8025>. Set `MAIL_SUPPRESS_SEND=1` to skip email entirely.

### 4. Database

```powershell
python -m flask init-db      # creates tables and the single Admin from .env
```

The same happens automatically the first time the app starts: missing tables
are created and, if no Admin exists yet, the Admin is created from
`ADMIN_EMAIL` / `ADMIN_PASSWORD`. The database is created from the model code;
nothing is created by hand.
There is no migration tool, so a schema change means backing up and
recreating `instance/emp.sqlite3`.

The local `instance/emp.sqlite3` already holds the demo data (courses,
examiners, students, bookings and results covering every examination stage),
so `flask run` opens straight into it. The database, its backups, demo
credentials and the demo seeding script are kept out of Git.

### 5. Run

One command opens everything (Redis monitor, Mailpit, Flask, Celery worker
and beat) in separate Windows Terminal tabs, then opens the app and the inbox;
see the comments at the top of the script for the viva walkthrough:

```bash
./start_viva.sh            # Git Bash; from PowerShell: & "C:\Program Files\Git\bin\bash.exe" start_viva.sh
```

Or start each part yourself in its own terminal:

```powershell
python -m flask run                                              # http://127.0.0.1:5000
python -m celery -A celery_worker.celery worker --pool=solo -l info
python -m celery -A celery_worker.celery beat -l info
# + MailHog/Mailpit, and Redis running in WSL
```

`--pool=solo` is needed on Windows. To run a scheduled job immediately:

```powershell
python -m flask run-job reminders
python -m flask run-job report --month 2026-09
```

(or use the buttons on the Admin dashboard, which go through the worker).

## Deployment (free: Render + Neon + Mailtrap)

`render.yaml` is a Render Blueprint for one free web service and one free
Key Value (Redis) instance. The free plan has no background workers, so
`start.sh` runs the Celery worker with beat embedded (`-B`) next to gunicorn
in the same container.

- **Database:** Postgres on Neon (free). Set `DATABASE_URL` to its
  connection string; tables and the Admin are created on first start. The
  Render disk is wiped on every restart, so SQLite is not used there.
- **Email:** the Mailtrap sandbox (`sandbox.smtp.mailtrap.io`, port 2525)
  catches every email in one online inbox, like Mailpit. Render's free plan
  blocks SMTP ports 25, 465 and 587.
- **Staying awake:** a free service sleeps after 15 minutes without traffic,
  which also stops the scheduled jobs. An uptime monitor pinging `/health`
  every 5 minutes keeps it running.

Steps: create the Neon database and the Mailtrap inbox, then in Render choose
*New → Blueprint* with this repository and fill in the values marked
`sync: false` (`DATABASE_URL`, `ADMIN_EMAIL`, `ADMIN_PASSWORD`,
`MAIL_USERNAME`, `MAIL_PASSWORD`, `APP_BASE_URL`).

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `SECRET_KEY`, `JWT_SECRET_KEY` | dev-only values | Signing keys. **Set real values.** |
| `JWT_EXPIRES_HOURS` | `8` | Token lifetime |
| `DATABASE_FILENAME` | `emp.sqlite3` | SQLite file inside `instance/` |
| `DATABASE_URL` | – | Database URL (e.g. Neon Postgres); replaces the SQLite file |
| `TIMEZONE_OFFSET_MINUTES`, `TIMEZONE_NAME` | `330`, `IST` | Local time for windows and slots |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD`, `ADMIN_NAME` | – | Initial Admin for `init-db` |
| `REDIS_URL` | `redis://127.0.0.1:6379/0` | Cache (`memory://` for an in-process cache) |
| `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND` | Redis DB 1 and 2 | Celery |
| `CELERY_TIMEZONE` | `Asia/Kolkata` | Time zone of the beat schedule |
| `REMINDER_HOUR`, `REMINDER_MINUTE` | `18`, `0` | Daily reminder time |
| `CACHE_DEFAULT_TTL`, `CACHE_STATS_TTL` | `300`, `60` | Cache expiry (seconds) |
| `MAIL_SERVER`, `MAIL_PORT`, `MAIL_USERNAME`, `MAIL_PASSWORD`, `MAIL_USE_TLS`, `MAIL_DEFAULT_SENDER` | localhost:1025 | SMTP |
| `MAIL_SUPPRESS_SEND` | `0` | `1` = don't send emails |
| `APP_BASE_URL` | `http://127.0.0.1:5000` | Links inside emails |
| `CLIENT_IP_HEADER` | – | Header with the real client address, set by the proxy in front of the app (`True-Client-IP` on Render), so the login limit is per client |

## Rules enforced by the API

- Only one Admin exists (the model refuses a second one), created from `.env`
  on first start or by `init-db`; there is no admin or examiner registration. Every request re-checks the account is active and has the
  right role.
- Examiners create slots only while the examination is in *Slot Creation* and
  the slot window is open; they can edit or remove slots only then (before
  booking begins). A slot with active bookings is never removed.
- Students book only while the examination is *Booking Open* and the booking
  window is open, one active booking per examination (a partial unique index),
  never beyond capacity (re-counted inside the write transaction); a slot is
  marked *Full* automatically and becomes *Available* again on cancellation.
- Cancellation is allowed until the booking deadline and before the slot starts.
- Examiners evaluate only students booked into their own slots, after the slot
  has started and once the rubric totals 100%.
- Results are published only when booking is closed and every booking has a
  submitted evaluation; students see only their own published results.
- The Admin can reschedule a booking only before its slot starts, and can
  change a slot's examiner only before any evaluation exists for it.
- Bookings and evaluations are never deleted, so history is complete.

## Diagrams

**Architecture**: the browser talks only to the Flask API; Redis is the cache
and the Celery broker; the worker sends email, builds exports and reports.

![System architecture](docs/diagrams/architecture.png)

**Data model, part 1**: courses, examinations, rubrics, examiners, slots,
bookings and the waitlist.

![ER diagram part 1: examinations and bookings](docs/diagrams/er-exams-bookings.png)

**Data model, part 2**: evaluations and scores, plus export jobs, the activity
log and logged-out tokens.

![ER diagram part 2: marking and operations](docs/diagrams/er-marking-operations.png)

Open the `.html` files in `docs/diagrams/` for sharp, zoomable versions.

## API overview

The full API (every endpoint, parameter, request body, response and error) is
documented in [`docs/api.yaml`](docs/api.yaml) (OpenAPI 3). Paste it into
<https://editor.swagger.io> to browse it.

All endpoints are under `/api` and return JSON; errors look like
`{"error": "...", "errors": {"field": "..."}}`. Send the token as
`Authorization: Bearer <token>`.

| Area | Endpoints |
|---|---|
| Auth | `POST /auth/register`, `POST /auth/login`, `GET/PUT /auth/me`, `POST /auth/logout` |
| Admin | `/admin/stats`, `/admin/charts`, `/admin/courses`, `/admin/examinations` (+ `/status`, `/rubric`, `/examiners`, `/results`, `/publish`), `/admin/rubric/<id>`, `/admin/examiners`, `/admin/students` (+ `/import`), `/admin/slots` (+ `/reassign`), `/admin/bookings` (+ `/reschedule`, `/cancel`), `/admin/search`, `/admin/reports/monthly`, `/admin/jobs/reminders`, `/admin/audit` |
| Examiner | `/examiner/dashboard`, `/examiner/examinations` (+ `/slots`, `/students`), `/examiner/slots/<id>` (+ `/complete`), `/examiner/students`, `/examiner/bookings/<id>/evaluation` |
| Student | `/student/dashboard`, `/student/courses`, `/student/examinations`, `/student/slots/<id>/book`, `/student/slots/<id>/waitlist` (POST join, DELETE leave), `/student/bookings` (+ `/cancel`), `/student/results`, `/student/exports` (+ `/download`) |

## Tests

```powershell
python -m pytest
```

The suite uses an in-memory database, an in-process cache and eager Celery
tasks with emails captured, so Redis and MailHog are not needed.
