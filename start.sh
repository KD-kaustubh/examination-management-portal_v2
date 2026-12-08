#!/usr/bin/env bash
# Render start command: the free plan gives one container, so it runs the
# Celery worker (with beat embedded, -B) in the background and the web server
# in front.
set -e

celery -A celery_worker.celery worker -B --pool=solo -l info &
exec gunicorn "app:create_app()" --workers 1 --threads 4 --bind "0.0.0.0:${PORT:-5000}"
