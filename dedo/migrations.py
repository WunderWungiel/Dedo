"""One-off catalogue migrations run by the ``flask`` commands."""

import json
import re
from pathlib import Path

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


def _read_json(path):
    with open(path, encoding='utf-8') as handle:
        return json.load(handle)


def _file_category_map(raw):
    """Turn ``{"<file id>": [<category id>, …]}`` into integer-keyed lists."""
    if not isinstance(raw, dict):
        return {}
    result = {}
    for key, value in raw.items():
        try:
            file_id = int(key)
        except (TypeError, ValueError):
            continue
        if not isinstance(value, list):
            continue
        result[file_id] = sorted({
            category for category in value
            if isinstance(category, int) and not isinstance(category, bool)
        })
    return result


def _tag_file_categories(resolutions, categories_by_file):
    """Add a ``categories`` list to every file and collect the game's views.

    Returns the resolutions map, the game's sorted category ids, the sorted
    ``"<category id>:<WxH>"`` pairs its files sit at, and how many files carry
    a category.
    """
    if not isinstance(resolutions, dict):
        return resolutions, [], [], 0

    tagged = {}
    game_categories = set()
    category_resolutions = set()
    files_tagged = 0

    for resolution, models in resolutions.items():
        if not isinstance(models, dict):
            tagged[resolution] = models
            continue
        tagged_models = {}
        for model, files in models.items():
            if not isinstance(files, list):
                tagged_models[model] = files
                continue
            tagged_files = []
            for file in files:
                if not isinstance(file, dict):
                    tagged_files.append(file)
                    continue
                file_id = file.get('id')
                if isinstance(file_id, int) and not isinstance(file_id, bool):
                    categories = categories_by_file.get(file_id, [])
                else:
                    categories = []
                if categories:
                    files_tagged += 1
                for category in categories:
                    game_categories.add(category)
                    category_resolutions.add(f'{category}:{resolution}')
                if file.get('categories') != categories:
                    file = {**file, 'categories': categories}
                tagged_files.append(file)
            tagged_models[model] = tagged_files
        tagged[resolution] = tagged_models

    return tagged, sorted(game_categories), sorted(category_resolutions), files_tagged


def _replace(collection, documents):
    """Replace a small lookup collection wholesale, keeping _ids stable."""
    collection.delete_many({})
    if documents:
        collection.insert_many([{'_id': document['id'], **document}
                                for document in documents])


def import_dedomil(database, directory):
    """Load the scraped dedomil structure from ``directory`` into ``database``."""
    directory = Path(directory)
    site_file = directory / 'site.json'
    files_file = directory / 'file_categories.json'
    if not site_file.is_file() or not files_file.is_file():
        return {'imported': False, 'categories': 0, 'resolutions': 0,
                'vendors': 0, 'files': 0, 'games': 0}

    site = _read_json(site_file)
    categories_by_file = _file_category_map(_read_json(files_file))

    categories = []
    for category in site.get('categories') or []:
        if not isinstance(category, dict):
            continue
        if not isinstance(category.get('id'), int) or isinstance(category.get('id'), bool):
            continue
        categories.append({
            'id': category['id'],
            'name': category.get('name') or '',
            'note': category.get('note'),
            'resolutions': [name for name in category.get('resolutions') or []
                            if isinstance(name, str)],
            'lists_games': bool(category.get('lists_games')),
        })
    categories.sort(key=lambda category: category['id'])

    resolutions = []
    for key, name in (site.get('resolutions') or {}).items():
        if isinstance(name, str) and str(key).isdigit():
            resolutions.append({'id': int(key), 'name': name})
    resolutions.sort(key=lambda row: row['id'])

    vendors = []
    for key, name in (site.get('vendors') or {}).items():
        if isinstance(name, str) and str(key).isdigit():
            vendors.append({'id': int(key), 'name': name})
    vendors.sort(key=lambda row: row['id'])

    _replace(database['categories'], categories)
    _replace(database['resolution_ids'], resolutions)
    _replace(database['vendor_ids'], vendors)

    games_collection = database['games']
    operations = []
    games_changed = 0
    files_tagged = 0

    for game in games_collection.find(
            {}, {'resolutions': 1, 'categories': 1, 'category_resolutions': 1}):
        tagged, game_categories, category_resolutions, tagged_count = \
            _tag_file_categories(game.get('resolutions'), categories_by_file)
        files_tagged += tagged_count

        changes = {}
        if tagged != game.get('resolutions'):
            changes['resolutions'] = tagged
        if game.get('categories') != game_categories:
            changes['categories'] = game_categories
        if game.get('category_resolutions') != category_resolutions:
            changes['category_resolutions'] = category_resolutions
        if not changes:
            continue

        operations.append(UpdateOne({'_id': game['_id']}, {'$set': changes}))
        games_changed += 1
        if len(operations) >= 200:
            games_collection.bulk_write(operations, ordered=False)
            operations = []

    if operations:
        games_collection.bulk_write(operations, ordered=False)

    return {
        'imported': True,
        'categories': len(categories),
        'resolutions': len(resolutions),
        'vendors': len(vendors),
        'files': files_tagged,
        'games': games_changed,
    }
