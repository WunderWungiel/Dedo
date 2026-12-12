import click

from . import db, migrations


@click.command()
def create_indexes():
    """Create the MongoDB indexes the app relies on."""
    names = db.create_indexes()
    click.echo("Created indexes: " + ", ".join(names))


@click.command()
def migrate_catalogue():
    """Store integer download counts and dedomil file ids."""
    counts = migrations.migrate_catalogue(db.get_collection('games'))
    click.echo(
        f"Games changed: {counts['games']}, "
        f"files given an id: {counts['files_with_id']}, "
        f"downloads converted: {counts['downloads_converted']}"
    )
