"""Celery setup: every task runs inside a Flask app context.

Run the worker and the scheduler (Windows needs the solo pool):

    celery -A celery_worker.celery worker --pool=solo -l info
    celery -A celery_worker.celery beat -l info
"""

from celery import Celery, Task
from celery.schedules import crontab
from flask import current_app, has_app_context


def celery_init_app(app):
    class FlaskTask(Task):
        def __call__(self, *args, **kwargs):
            # Eager tasks (tests) already run inside the request's app context.
            if has_app_context() and current_app._get_current_object() is app:
                return self.run(*args, **kwargs)
            with app.app_context():
                return self.run(*args, **kwargs)

    config = app.config
    celery = Celery(app.import_name, task_cls=FlaskTask)
    celery.conf.update(
        broker_url=config["CELERY_BROKER_URL"],
        result_backend=config["CELERY_RESULT_BACKEND"],
        timezone=config["CELERY_TIMEZONE"],
        enable_utc=True,
        task_always_eager=config["CELERY_TASK_ALWAYS_EAGER"],
        task_eager_propagates=True,
        task_ignore_result=False,
        result_expires=3600,
        broker_connection_retry_on_startup=True,
        # Fail fast when Redis is down instead of hanging the web request.
        broker_connection_timeout=2,
        broker_transport_options={"socket_connect_timeout": 1, "socket_timeout": 3, "max_retries": 0},
        result_backend_transport_options={"socket_connect_timeout": 1, "socket_timeout": 3},
        redis_socket_connect_timeout=1,
        redis_socket_timeout=3,
        redis_retry_on_timeout=False,
        imports=("backend.tasks",),
        beat_schedule={
            "daily-examination-reminders": {
                "task": "emp.send_daily_reminders",
                "schedule": crontab(hour=config["REMINDER_HOUR"], minute=config["REMINDER_MINUTE"]),
            },
            "monthly-examination-report": {
                "task": "emp.send_monthly_report",
                # 08:00 on the first day of every month, for the month just ended.
                "schedule": crontab(minute=0, hour=8, day_of_month=1),
            },
        },
    )
    celery.set_default()
    app.extensions["celery"] = celery
    return celery
