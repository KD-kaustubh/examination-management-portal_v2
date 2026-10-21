import click
from flask.cli import with_appcontext

from app.db_init import InitializationError, init_db


@click.command("init-db")
@with_appcontext
def init_db_command():
    """Create database tables and the initial Admin account if missing."""
    try:
        admin, created = init_db()
    except InitializationError as exc:
        raise click.ClickException(str(exc))
    if created:
        click.echo(f"Database ready. Created Admin account {admin.email}.")
    else:
        click.echo(f"Database ready. Admin already exists ({admin.email}); left unchanged.")
