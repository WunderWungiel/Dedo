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


@click.command()
@click.argument('directory', required=False, default='db/dedomil')
def import_dedomil(directory):
    """Load dedomil's scraped categories and numeric ids into MongoDB."""
    counts = migrations.import_dedomil(db.client[db.MONGO_DB], directory)
    if not counts['imported']:
        click.echo(f"No dedomil structure in {directory}; nothing imported.")
        return
    click.echo(
        f"Categories: {counts['categories']}, "
        f"resolutions: {counts['resolutions']}, "
        f"vendors: {counts['vendors']}, "
        f"files tagged: {counts['files']}, "
        f"games changed: {counts['games']}"
    )
