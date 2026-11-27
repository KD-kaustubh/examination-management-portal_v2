#!/usr/bin/env bash
# =============================================================================
#  start_viva.sh: start everything for the EMP V2 demo, each in its own tab
# =============================================================================
#
#  HOW TO RUN (from the project folder)
#    Git Bash:    ./start_viva.sh
#    PowerShell:  & "C:\Program Files\Git\bin\bash.exe" start_viva.sh
#                 (plain `bash` in PowerShell is WSL's bash, which can't run this; `sh` doesn't exist)
#    Other port:  PORT=5001 ./start_viva.sh     (if port 5000 is busy, e.g. MAD1 is running)
#
#  WHAT IT OPENS (one Windows Terminal window called "EMP viva", one tab each)
#    1. Redis     live view of every cache read/write (redis-cli monitor, runs in WSL)
#    2. Mailpit   fake email server; every email the app sends appears in its inbox
#    3. Flask     the app itself (API + Vue UI)
#    4. Worker    Celery worker: runs the background jobs (CSV export, emails)
#    5. Beat      Celery beat: the scheduler (daily reminder, monthly report)
#    Then it opens the app and the Mailpit inbox in your browser.
#    Without Windows Terminal each part opens in a separate window instead.
#
#  BEFORE THE VIVA (one time)
#    - venv created and requirements installed:  python -m venv venv
#                                                  venv\Scripts\activate
#                                                  pip install -r requirements.txt
#    - .env present (copy .env.example) and instance\emp.sqlite3 holds the demo data.
#    - Redis installed in WSL Ubuntu (it starts by itself with WSL).
#    - Mailpit at C:\Users\<you>\tools\mailpit\mailpit.exe (or set MAILPIT=... below).
#
#  STOPPING
#    Close the "EMP viva" window (or press Ctrl+C in each tab).
#
#  SUGGESTED VIVA WALKTHROUGH
#    Admin
#      - Dashboard: totals, the four Chart.js charts, Redis cache status.
#      - Examinations > MLF Viva: timeline stepper, Open/Close a stage (window dates follow),
#        Rubric tab (must total 100%), Examiners tab (assign / unassign).
#      - Examiners: add one (password entered twice, gets a proctor ID).
#      - Slots: reschedule a slot, reassign it to another examiner.
#      - Bookings: search as you type, reschedule a booking to another slot.
#      - BDM Assessment > Results: publishing is blocked until every student is evaluated.
#      - Dashboard > "Email monthly report" and "Send daily reminders now", then show them
#        arriving in Mailpit and the task lines in the Worker tab.
#    Examiner
#      - Dashboard: assigned exams, slots, booked students, pending evaluations.
#      - SE Project Demo: create a slot, or "Split this time range" into several slots.
#      - BDM / PDSA: evaluate with the rubric (live weighted total), Mark absent,
#        then "Mark examination as completed".
#    Student
#      - Dashboard: available exams and slots, upcoming bookings, results.
#      - MLF Viva: book a slot (Full slots can't be booked, one booking per exam), cancel it.
#      - Results: rubric breakdown, remarks, Download scorecard.
#      - "Export history (CSV)": runs in the Worker tab, toast + download, email in Mailpit.
#      - Examiners appear only by proctor ID.
#    Also show
#      - Redis tab while browsing examinations: cache GET / SETEX lines, then DEL after a booking.
#      - Phone view (browser dev tools) and the install / "add to desktop" icon.
#      - Run the tests:  venv\Scripts\python -m pytest
# =============================================================================

set -u

PORT="${PORT:-5000}"
MAILPIT="${MAILPIT:-$USERPROFILE\\tools\\mailpit\\mailpit.exe}"
WSL_DISTRO="${WSL_DISTRO:-Ubuntu}"

cd "$(dirname "$0")" || exit 1
PROJECT="$(pwd -W 2>/dev/null || pwd)"
export MSYS_NO_PATHCONV=1   # keep Windows arguments like /k untouched

fail() { echo "ERROR: $*"; exit 1; }

# --- Checks ------------------------------------------------------------------
[ -f venv/Scripts/python.exe ] || fail "venv not found. Create it first (see BEFORE THE VIVA above)."
[ -f .env ] || fail ".env not found. Copy .env.example to .env and fill it in."
[ -f instance/emp.sqlite3 ] || fail "instance/emp.sqlite3 not found (the demo database)."
if netstat -ano 2>/dev/null | grep -q "127.0.0.1:${PORT} .*LISTENING"; then
  fail "Port ${PORT} is already in use. Stop that app or run: PORT=5001 ./start_viva.sh"
fi

echo "Checking Redis in WSL..."
if [ "$(wsl.exe -d "$WSL_DISTRO" -e redis-cli ping 2>/dev/null | tr -d '\r')" != "PONG" ]; then
  echo "Redis is not running; starting it (WSL may ask for your Linux password)..."
  wsl.exe -d "$WSL_DISTRO" -e sudo service redis-server start
  [ "$(wsl.exe -d "$WSL_DISTRO" -e redis-cli ping 2>/dev/null | tr -d '\r')" = "PONG" ] || fail "Redis did not start."
fi

MAILPIT_CMD="\"$MAILPIT\""
if [ ! -f "$(cygpath -u "$MAILPIT" 2>/dev/null || echo "$MAILPIT")" ]; then
  echo "WARNING: Mailpit not found at $MAILPIT; emails will not be shown."
  MAILPIT_CMD="echo Mailpit not found at $MAILPIT"
fi

# --- What each tab runs (cmd.exe keeps the window open after a crash) ---------
ACTIVATE="venv\\Scripts\\activate.bat"
FLASK="$ACTIVATE && python -m flask run --port $PORT"
WORKER="$ACTIVATE && python -m celery -A celery_worker.celery worker --pool=solo -l info"
BEAT="$ACTIVATE && python -m celery -A celery_worker.celery beat -l info -s instance\\celerybeat-schedule"
REDIS="wsl.exe -d $WSL_DISTRO -e redis-cli monitor"

# --- Open the tabs -------------------------------------------------------------
if command -v wt.exe >/dev/null 2>&1; then
  tab() {  # title, command
    wt.exe -w "EMP viva" new-tab --title "$1" --suppressApplicationTitle -d "$PROJECT" cmd.exe /k "$2"
    sleep 1
  }
else
  tab() {
    cmd.exe /c start "$1" /d "$PROJECT" cmd.exe /k "$2"
    sleep 1
  }
fi

echo "Opening the tabs..."
tab "Redis" "$REDIS"
tab "Mailpit" "$MAILPIT_CMD"
tab "Flask" "$FLASK"
tab "Worker" "$WORKER"
tab "Beat" "$BEAT"

# --- Open the browser once Flask answers ------------------------------------
echo "Waiting for Flask on port $PORT..."
for _ in $(seq 1 30); do
  if curl -s "http://127.0.0.1:${PORT}/health" >/dev/null 2>&1; then
    cmd.exe /c start "" "http://127.0.0.1:${PORT}/"
    cmd.exe /c start "" "http://localhost:8025/"
    echo "Ready: app http://127.0.0.1:${PORT}  |  emails http://localhost:8025"
    exit 0
  fi
  sleep 1
done
echo "Flask did not answer within 30 seconds; check the Flask tab for errors."
