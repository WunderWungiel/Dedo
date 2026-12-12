"""One-off catalogue migrations run by ``flask migrate-catalogue``."""

import re

from pymongo import UpdateOne

# The id dedomil gives a file: /games/<game>/download/<file> or download-jar.
FILE_ID_PATTERN = re.compile(r'/download(?:-jar)?/(\d+)$')


def _downloads_int(value):
    """Return (integer downloads, whether the stored value was converted)."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value, False
    try:
        return int(value), True
    except (TypeError, ValueError, OverflowError):
        return 0, True


def _file_id(file):
    link = file.get('link')
    if not isinstance(link, str):
        return None
    match = FILE_ID_PATTERN.search(link)
    return int(match.group(1)) if match else None


def _files_with_ids(resolutions):
    """Copy the resolution map, adding an ``id`` to files whose link names one."""
    if not isinstance(resolutions, dict):
        return resolutions, 0

    count = 0
    migrated = {}
    for resolution, models in resolutions.items():
        if not isinstance(models, dict):
            migrated[resolution] = models
            continue
        migrated_models = {}
        for model, files in models.items():
            if not isinstance(files, list):
                migrated_models[model] = files
                continue
            migrated_files = []
            for file in files:
                if isinstance(file, dict):
                    file_id = _file_id(file)
                    if file_id is not None and file.get('id') != file_id:
                        file = {**file, 'id': file_id}
                        count += 1
                migrated_files.append(file)
            migrated_models[model] = migrated_files
        migrated[resolution] = migrated_models
    return migrated, count


def migrate_catalogue(collection):
    """Store integer ``downloads`` and dedomil file ``id``s; return what changed."""
    operations = []
    files_with_id = 0
    downloads_converted = 0

    for game in collection.find({}, {'downloads': 1, 'resolutions': 1}):
        changes = {}

        downloads, converted = _downloads_int(game.get('downloads'))
        if converted:
            changes['downloads'] = downloads
            downloads_converted += 1

        resolutions, assigned = _files_with_ids(game.get('resolutions'))
        if assigned:
            changes['resolutions'] = resolutions
            files_with_id += assigned

        if changes:
            operations.append(UpdateOne({'_id': game['_id']}, {'$set': changes}))

    if operations:
        collection.bulk_write(operations, ordered=False)

    return {
        'games': len(operations),
        'files_with_id': files_with_id,
        'downloads_converted': downloads_converted,
    }
