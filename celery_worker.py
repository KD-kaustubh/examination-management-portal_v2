"""Celery entry point: `celery -A celery_worker.celery worker --pool=solo -l info`."""

from app import create_app

flask_app = create_app()
celery = flask_app.extensions["celery"]

import backend.tasks  # noqa: E402,F401  (registers the tasks)
