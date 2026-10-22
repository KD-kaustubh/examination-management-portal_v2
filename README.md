# Examination Management Portal (EMP)

A role-based web application for running slot-based examinations such as vivas
and practicals. An **Admin** sets up courses, examinations and marking rubrics,
**Examiners** publish time slots and evaluate the students who book them, and
**Students** book a slot, attend, and view their results once the Admin
publishes them.

Built with Flask, SQLAlchemy and SQLite, with server-rendered Jinja2 pages and
Bootstrap styling. No JavaScript is used.

## Features by role

### Admin
- Approve or reject examiner registrations.
- Create and edit courses; archive a course to stop new examinations for it.
- Create and edit examinations: course, type, duration, maximum marks, the
  slot-creation and booking windows, and status.
- Define the marking rubric for each examination (criteria with maximum marks
  and percentage weightage).
- Assign approved examiners to examinations, and unassign them.
- Track evaluation progress per examination and publish results.

### Examiner
- Register, then log in once approved by the Admin.
- See assigned examinations and whether slot creation is open.
- Create, edit and cancel their own slots (date, start and end time, capacity).
- See the students booked into their slots.
- Evaluate each student against the rubric: save drafts, then submit.

### Student
- Register and log in immediately.
- Browse examinations whose booking window is open and book one slot each.
- Cancel a booking (within the rules below) and book another slot.
- See upcoming bookings and booking history.
- View published results with a per-criterion breakdown.

## Technology stack

| Area | Technology |
|---|---|
| Language | Python (developed and tested with 3.12) |
| Web framework | Flask 3.1.3 |
| Database and ORM | SQLite with Flask-SQLAlchemy 3.1.1 |
| Login sessions | Flask-Login 0.6.3 |
| Forms and CSRF protection | Flask-WTF 1.3.0 |
| Configuration | python-dotenv 1.2.4 (`.env` file) |
| Templates and styling | Jinja2, Bootstrap 5.3.3 (loaded from a CDN) |
| Tests | pytest 9.1.1 |

Exact versions are pinned in `requirements.txt`.

## Project structure

```
app.py               create_app() factory, Flask-Login and CSRF setup, entry point
config.py            Config and TestConfig
backend/
  models.py          SQLAlchemy models, constraints and integrity checks
  controllers.py     all routes, forms and the role_required decorator
  db_init.py         table creation, initial Admin seeding, `flask init-db`
templates/           Jinja2 templates (base.html holds the navigation bar)
static/styles/       style.css
tests/               pytest suite (conftest.py and helpers.py hold shared fixtures)
instance/            local SQLite database, created automatically, not tracked
```

## Setup (Windows PowerShell)

```powershell
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Then edit `.env` (see the next section). At minimum set `SECRET_KEY`,
`ADMIN_EMAIL` and `ADMIN_PASSWORD`. The `.env` file is ignored by Git; keep real
secrets only there.

On macOS or Linux the equivalents are `source venv/bin/activate` and
`cp .env.example .env` (not tested).

## Environment variables

| Variable | Used by | Default | Purpose |
|---|---|---|---|
| `SECRET_KEY` | `config.py` | `dev-only-insecure-key` | Signs session cookies and CSRF tokens. **The default is for local development only.** |
| `DATABASE_FILENAME` | `config.py` | `emp.sqlite3` | SQLite file name inside `instance/` |
| `TIMEZONE_OFFSET_MINUTES` | `config.py` | `330` | Offset from UTC for entering and showing window times |
| `TIMEZONE_NAME` | `config.py` | `IST` | Label shown next to times |
| `ADMIN_EMAIL` | `flask init-db` | none | Email of the initial Admin |
| `ADMIN_PASSWORD` | `flask init-db` | none | Password of the initial Admin (at least 8 characters) |
| `ADMIN_NAME` | `flask init-db` | `Administrator` | Display name of the initial Admin |
| `FLASK_APP`, `FLASK_DEBUG` | Flask command line | set in `.env.example` | Point `flask run` at `app.py` and enable debug mode |

## Database and running the app

Create the tables and the initial Admin:

```powershell
flask init-db
```

- Creates any missing tables in `instance/emp.sqlite3`. Existing data is never
  dropped.
- Creates the Admin from `ADMIN_EMAIL` / `ADMIN_PASSWORD` only if no Admin
  exists. It is safe to run again; an existing Admin's password is never reset.
- Fails with a clear message if no Admin exists and the credentials are missing.
- There is no other way to create an Admin; public registration never allows it.

Start the development server:

```powershell
flask run
```

or `python app.py`. Open http://127.0.0.1:5000/. Logged-out visitors are sent
to the login page and logged-in users to their dashboard. `GET /health` returns
`{"status": "ok"}`.

Tables are also created automatically when the app starts, but the Admin
account is only created by `flask init-db`.

## Running the tests

```powershell
python -m pytest
```

- Tests use an in-memory SQLite database, so `instance/emp.sqlite3` is never
  touched.
- CSRF protection stays enabled in tests; each POST submits the real token from
  the rendered page.
- Time-dependent tests pin the application clock, so results do not depend on
  the current date.
- The full suite takes a few minutes, mainly because every test user's password
  is hashed with the deliberately slow scrypt algorithm.

## Demo walkthrough

1. Run `flask init-db` and log in with `ADMIN_EMAIL` / `ADMIN_PASSWORD`.
2. In a private window, register an **Examiner**. Logging in shows "awaiting
   Admin approval".
3. As Admin, open **Manage examiners** and approve them.
4. **Manage courses** → add a course.
5. **Manage examinations** → add an examination with a slot-creation window that
   is open now and a booking window that opens after it closes.
6. On the examination's edit page, add rubric criteria until the weightage total
   is 100%, and assign the examiner.
7. As the Examiner, open **Manage slots** and add a slot.
8. Register a **Student** (no approval needed). Once the booking window is open,
   **Browse examinations** → **View slots** → **Book**. A booking can be
   cancelled from **My bookings** and another slot booked.
9. Once the slot has started, the Examiner opens **Students** → **Evaluate**,
   saves a draft, then submits.
10. As Admin, open the examination's **Results** page to track progress. After
    the booking window has closed and every booking has a submitted evaluation,
    click **Publish results**.
11. As the Student, open **Results** in the navigation bar to see the total and
    the per-criterion marks.

Each step depends on the current time (open windows, slots that have started,
a closed booking window), so a live demo needs windows and slots set relative
to the current time. The Admin can edit the windows between steps.

## Business rules

### Time handling
- Window times are typed and shown in local time (`TIMEZONE_NAME`) and stored in
  UTC. Timestamps such as booking, evaluation and publication times are also
  stored in UTC.
- Slot dates and times are local wall-clock values (IST by default) and are
  stored without conversion.
- Windows include both their opening and closing instants.

### Courses and examinations
- Course codes are unique (case-insensitive), stored in upper case, and use
  letters, digits, `-` or `_` only.
- New examinations can only use active courses. Courses are archived, never
  deleted.
- A window needs both an opening and a closing time, the close must come after
  the open, and booking cannot open before slot creation closes.
- Examination **status** is informational: no feature depends on it. The only
  rule is that `slot_creation` requires the slot-creation window, and
  `booking_open`, `closed` and `completed` require both windows.

### Rubric
- Criterion names are unique within an examination (case-insensitive).
- Maximum marks must be greater than 0; weightage must be greater than 0 and at
  most 100.
- Total weightage can never exceed 100%. Criteria can be added gradually, but
  evaluation cannot start until the total is **exactly 100%**.
- The rubric is locked (no add, edit or delete) once any evaluation exists for
  the examination, including drafts.

### Examiners
- Examiners must be approved and active to log in or use any examiner page.
- Only approved, active examiners can be assigned to an examination. An
  examiner cannot be unassigned while they have slots for it.
- An examiner with any non-cancelled booking in their slots cannot be rejected.
- Slots of an examiner who is not approved and active are hidden from students
  and cannot be booked.

### Slots
- Slots can be created and edited only by examiners assigned to the examination,
  and only while its slot-creation window is open.
- Dates cannot be in the past, and a slot for today cannot start in the past.
- A slot must be at least as long as the examination's duration.
- An examiner's non-cancelled slots on the same date cannot overlap.
- Capacity is a whole number of at least 1 and cannot be lowered below the
  number of active bookings.
- Once a slot has active bookings, its date and times cannot change.
- Cancelling a slot keeps it as history and is allowed outside the window, but
  is refused while it has active bookings.

### Booking
- The examination's booking window must be open and its course active.
- The slot must be open, not started yet, and have a free seat.
- A student can hold only one active (booked or completed) booking per
  examination. This is also enforced by a partial unique index in the database.
- Free seats are always calculated from active bookings (capacity minus
  non-cancelled bookings). After inserting a booking, the seats are counted
  again in the same transaction and the booking is rolled back if the slot is
  over capacity.

### Cancellation
- Students can cancel only their own bookings with status `booked`.
- Cancellation is allowed only while the booking window is open and before the
  slot starts. Completed bookings cannot be cancelled.
- Cancelled bookings are kept as history and free their seat.

### Evaluation
- Only the examiner who owns the slot can evaluate, and only once the slot has
  started.
- **Save draft** accepts a partial set of scores; a draft has no total. Clearing
  a box removes that score from the draft.
- **Submit evaluation** requires a score for every criterion. The server stores
  the weighted total:

  ```
  total = round( Σ  marks_awarded / criterion.maximum_marks
                    × criterion.weightage / 100
                    × examination.maximum_marks , 2 )
  ```

- Scores must be numbers from 0 to the criterion maximum. Submitting marks the
  booking `completed`.
- Submitted and published evaluations are read-only. Absent students are
  recorded as 0 marks with the remark "Absent".
- Once any evaluation exists, the examination's course, duration, maximum marks
  and booking window can no longer be changed.

### Publication and results
- Results can be published only when:
  1. they have not been published already,
  2. the booking window has closed (strictly after its closing time),
  3. there is at least one non-cancelled booking, and
  4. every non-cancelled booking has a submitted evaluation.
- Cancelled bookings are excluded from all of these counts.
- Publishing is a single transaction: every evaluation becomes `published` with
  the same `published_at`, and the examination is marked `results_published`.
  If anything fails, nothing changes. Examination status is not changed.
- After publication the examination edit form is read-only. There is no
  un-publish.
- Students see only their own results, and only when both the evaluation is
  `published` and the examination is marked `results_published`. Results of
  archived courses remain visible.

## Security

- **Passwords** are stored as salted scrypt hashes (Werkzeug).
- **CSRF**: every POST form, including logout, carries a Flask-WTF token. A
  missing or invalid token returns HTTP 400. All changes use POST.
- **Authorization** is enforced on the server by `role_required`, which re-checks
  the login, role, examiner approval and account activation on every request.
  A user with the wrong role gets HTTP 403. Hiding links is not relied on.
- **Ownership**: records that belong to another user (slots, bookings,
  evaluations, results) or to an unassigned examination return HTTP 404, so
  their existence is not revealed.
- **Login**: one generic message for a wrong email or password; pending,
  rejected and deactivated accounts are refused. A `next` redirect is followed
  only for paths on this site.
- **Registration** offers only Student and Examiner; the role is checked against
  an allow-list on the server.
- **Database integrity**: SQLite foreign keys are enabled on every connection,
  and unique and CHECK constraints back up the form validation. Expected
  validation and integrity errors are rolled back and shown as messages.

## Routes

`*` marks routes that redirect logged-in users to their dashboard.

### Public

| Method | Route | Purpose |
|---|---|---|
| GET | `/health` | Health check |
| GET | `/` | Redirects to the login page or the user's dashboard |
| GET, POST | `/register` * | Register as Student or Examiner |
| GET, POST | `/login` * | Log in |
| POST | `/logout` | Log out (requires login) |

### Admin

| Method | Route | Purpose |
|---|---|---|
| GET | `/admin/dashboard` | Dashboard with counts and links |
| GET | `/admin/examiners` | Pending and reviewed examiners |
| POST | `/admin/examiners/<user_id>/approve` | Approve an examiner |
| POST | `/admin/examiners/<user_id>/reject` | Reject an examiner |
| GET | `/admin/courses` | List courses |
| GET, POST | `/admin/courses/new` | Add a course |
| GET, POST | `/admin/courses/<course_id>/edit` | Edit a course |
| GET | `/admin/examinations` | List examinations |
| GET, POST | `/admin/examinations/new` | Add an examination |
| GET, POST | `/admin/examinations/<exam_id>/edit` | Edit an examination; rubric and examiner sections |
| POST | `/admin/examinations/<exam_id>/examiners` | Assign an examiner |
| POST | `/admin/examinations/<exam_id>/examiners/<user_id>/remove` | Unassign an examiner |
| POST | `/admin/examinations/<exam_id>/criteria` | Add a rubric criterion |
| GET, POST | `/admin/criteria/<criterion_id>/edit` | Edit a rubric criterion |
| POST | `/admin/criteria/<criterion_id>/delete` | Delete a rubric criterion |
| GET | `/admin/examinations/<exam_id>/results` | Evaluation progress and publication readiness |
| POST | `/admin/examinations/<exam_id>/publish` | Publish results |

### Examiner (approved and active)

| Method | Route | Purpose |
|---|---|---|
| GET | `/examiner/dashboard` | Assigned examinations and slot-creation status |
| GET | `/examiner/examinations/<exam_id>/slots` | Own slots for an assigned examination |
| GET, POST | `/examiner/examinations/<exam_id>/slots/new` | Add a slot |
| GET, POST | `/examiner/slots/<slot_id>/edit` | Edit an own slot |
| POST | `/examiner/slots/<slot_id>/cancel` | Cancel an own slot |
| GET | `/examiner/examinations/<exam_id>/students` | Students booked into own slots |
| GET, POST | `/examiner/bookings/<booking_id>/evaluate` | Save or submit an evaluation; read-only once submitted |

### Student

| Method | Route | Purpose |
|---|---|---|
| GET | `/student/dashboard` | Open examinations, upcoming bookings, result count |
| GET | `/student/examinations` | Examinations open for booking |
| GET | `/student/examinations/<exam_id>` | Bookable slots of an examination |
| POST | `/student/slots/<slot_id>/book` | Book a slot |
| GET | `/student/bookings` | Upcoming bookings and history |
| POST | `/student/bookings/<booking_id>/cancel` | Cancel an own booking |
| GET | `/student/results` | Own published results |
| GET | `/student/results/<evaluation_id>` | Result details |

## Known limitations and demo notes

This is an academic project intended to run locally. It is **not** prepared
for production deployment.

- **Development-only defaults:** the fallback `SECRET_KEY`, `python app.py`
  running with `debug=True`, and `FLASK_DEBUG=1` in `.env.example` are for local
  use only.
- **Internet needed for styling:** Bootstrap is loaded from a CDN.
- **Not implemented:** admin cancellation of bookings, reassigning slots to
  another examiner, un-publishing results, a screen to deactivate accounts
  (the `is_active` flag is enforced if set in the database), password reset,
  email notifications, search and pagination.
- **Slot status `closed`** exists in the data model, but no screen sets it.
- **Fixed timezone offset:** there is no daylight-saving handling, which suits
  IST.
- **SQLite** allows one writer at a time. Booking asks the student to try again
  if the database is busy; behaviour under heavy concurrent load has not been
  tested.
- **Errors** use Flask's default 400, 403 and 404 pages, and cancelling a
  booking or slot has no confirmation step.

## License

MIT, see [LICENSE](LICENSE).
