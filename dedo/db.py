import functools
import os
import re
import secrets
from datetime import UTC, datetime, timedelta

import pymongo
from pymongo.errors import DuplicateKeyError, WriteError

from .cache import ttl_cache
from .config import MONGO_DB, MONGO_URI, config

# Only these fields may be used as a sort key; the value is the stored name.
SORT_FIELDS = {"downloads": "downloads", "id": "id", "date": "date"}

client = pymongo.MongoClient(
    MONGO_URI,
    serverSelectionTimeoutMS=4000,
    connectTimeoutMS=4000,
)


def get_collection(collection_name):
    return client[MONGO_DB].get_collection(collection_name)


def utcnow() -> datetime:
    """The current UTC time, naive, as pymongo returns stored datetimes."""
    return datetime.now(UTC).replace(tzinfo=None)


@functools.cache
def get_download_salt() -> str:
    """The salt for download client keys, the same in every worker process.

    DEDO_DOWNLOAD_SALT wins. Otherwise the first process to ask stores a random
    salt in the settings collection, and every other process reads that one.
    """
    salt = os.environ.get('DEDO_DOWNLOAD_SALT')
    if salt:
        return salt
    settings = get_collection('settings')
    settings.update_one({'_id': 'download_salt'},
                        {'$setOnInsert': {'value': secrets.token_hex(32)}},
                        upsert=True)
    return settings.find_one({'_id': 'download_salt'})['value']


def _title_regex(query):
    """Escape the user's text so it searches literally, or None when empty."""
    query = (query or '').strip()[:100]
    if not query:
        return None
    return re.compile(re.escape(query), re.IGNORECASE)


def _game_conditions(conditions=None, resolution=None):
    conditions = dict(conditions or {})
    if resolution:
        conditions[f'resolutions.{resolution}'] = {'$exists': True}
    return conditions


def ping():
    # Leave time for /healthz to respond before Compose's four-second HTTP timeout.
    with pymongo.timeout(3):
        client.admin.command("ping")


def create_indexes():
    games_collection = get_collection('games')
    events = get_collection('download_events')
    searches = get_collection('searches')
    event_indexes = [
        events.create_index([("client", 1), ("file_id", 1), ("at", -1)],
                            name="download_client_file_at"),
        events.create_index([("at", 1)], name="download_events_ttl",
                            expireAfterSeconds=35 * 86400),
        events.create_index([("at", -1), ("game_id", 1)], name="download_at_game"),
    ]
    search_indexes = [
        searches.create_index([("at", -1)], name="search_at_ttl",
                              expireAfterSeconds=7 * 86400),
    ]
    resolution_ids = get_collection('resolution_ids')
    vendor_ids = get_collection('vendor_ids')
    lookup_indexes = [
        games_collection.create_index([("categories", 1)], name="categories"),
        games_collection.create_index([("category_resolutions", 1)],
                                      name="category_resolutions"),
        resolution_ids.create_index([("id", 1)], unique=True,
                                    name="resolution_id_unique"),
        resolution_ids.create_index([("name", 1)], name="resolution_name"),
        vendor_ids.create_index([("id", 1)], unique=True,
                                name="vendor_id_unique"),
        vendor_ids.create_index([("name", 1)], name="vendor_name"),
    ]
    try:
        game_indexes = [
            games_collection.create_index([("id", 1)], unique=True, name="id_unique"),
            games_collection.create_index([("vendor", 1)], name="vendor"),
            games_collection.create_index([("downloads", -1)], name="downloads_desc"),
            games_collection.create_index([("banner", 1)], name="banner"),
        ]
    except DuplicateKeyError as error:
        duplicates = games_collection.aggregate([
            {'$group': {'_id': '$id', 'count': {'$sum': 1}}},
            {'$match': {'count': {'$gt': 1}}},
            {'$sort': {'_id': 1}},
        ])
        ids = [document['_id'] for document in duplicates]
        raise RuntimeError(
            f"Cannot create the unique id index; duplicate game ids: {ids}"
        ) from error
    return game_indexes + event_indexes + search_indexes + lookup_indexes


def count_games(conditions=None, resolution=None, limit=None):
    conditions = _game_conditions(conditions, resolution)
    total = get_collection('games').count_documents(conditions)
    if limit is not None:
        total = min(total, limit)
    return total


def count_search(query):
    regex = _title_regex(query)
    if regex is None:
        return 0
    return get_collection('games').count_documents({'title': regex})


def log_search(query: str) -> None:
    """Remember a search that returned at least one result."""
    get_collection('searches').insert_one({
        'query': query,
        'key': query.casefold().strip(),
        'at': utcnow(),
    })


def get_last_found(limit: int = 20) -> list[str]:
    """Recent distinct searches, newest first, in their latest spelling."""
    pipeline = [
        {'$sort': {'at': -1, '_id': -1}},
        {'$group': {'_id': '$key', 'query': {'$first': '$query'},
                    'at': {'$first': '$at'}, 'last_id': {'$first': '$_id'}}},
        {'$sort': {'at': -1, 'last_id': -1}},
        {'$limit': limit},
    ]
    return [document['query']
            for document in get_collection('searches').aggregate(pipeline)]


def count_searches_today() -> int:
    """Searches logged since 00:00 UTC."""
    today = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    return get_collection('searches').count_documents({'at': {'$gte': today}})


def get_top_games(page: int, limit: int = 50) -> list[dict]:
    """Top games by numerical downloads, tie-broken by ascending id."""
    per_page = config['per_page']
    skip = (page - 1) * per_page
    if skip >= limit:
        return []

    pipeline = [
        {'$addFields': {
            '_downloads': {
                '$convert': {
                    'input': '$downloads',
                    'to': 'long',
                    'onError': 0,
                    'onNull': 0,
                },
            },
        }},
        {'$sort': {'_downloads': -1, 'id': 1}},
        {'$limit': limit},
        {'$skip': skip},
        {'$limit': min(per_page, limit - skip)},
        {'$project': {'_downloads': 0, 'resolutions': 0, '_id': 0}},
    ]
    return get_collection('games').aggregate(pipeline).to_list()


@ttl_cache(300)
def top_month(limit: int = 50, days: int = 30) -> list[dict]:
    """The month's top games, at most limit, each with period_downloads.

    Events of games missing from the catalogue are skipped before the cap, so
    the list and its count always agree. Cached: it groups a month of events.
    """
    since = utcnow() - timedelta(days=days)
    ranked = get_collection('download_events').aggregate([
        {'$match': {'at': {'$gte': since}}},
        {'$group': {'_id': '$game_id', 'period_downloads': {'$sum': 1}}},
        {'$sort': {'period_downloads': -1, '_id': 1}},
    ]).to_list()

    rows = []
    games = get_collection('games')
    for start in range(0, len(ranked), limit):
        chunk = ranked[start:start + limit]
        found = {game['id']: game for game in games.find(
            {'id': {'$in': [row['_id'] for row in chunk]}},
            {'_id': 0, 'resolutions': 0})}
        for row in chunk:
            game = found.get(row['_id'])
            if game is not None:
                rows.append({**game, 'period_downloads': row['period_downloads']})
                if len(rows) == limit:
                    return rows
    return rows


def get_top_month(page: int, limit: int = 50, days: int = 30) -> list[dict]:
    """One page of the month's top games."""
    per_page = config['per_page']
    skip = (page - 1) * per_page
    return top_month(limit, days)[skip:skip + per_page]


def count_top_month(limit: int = 50, days: int = 30) -> int:
    """How many games the month's top list holds, at most limit."""
    return len(top_month(limit, days))


def search(query, page=None, return_total=False, sort=None):

    regex = _title_regex(query)
    if regex is None:
        return ([], 0) if return_total else []

    games_collection = get_collection('games')
    conditions = {'title': regex}
    projection = {'resolutions': 0, '_id': 0}

    cursor = games_collection.find(conditions, projection)

    if sort is not None:
        if sort not in SORT_FIELDS:
            raise ValueError(f"Unsupported sort: {sort}")
        sort_keys = [(SORT_FIELDS[sort], -1)]
        if sort != 'id':
            sort_keys.append(('id', -1))
        cursor = cursor.sort(sort_keys)

    if page is not None:
        skip = (page - 1) * config['per_page']
        cursor = cursor.skip(skip).limit(config['per_page'])

    results = cursor.to_list()
    results = [{**result, 'date': result['date'].strftime("%d.%m.%Y")} for result in results]

    if return_total:
        return results, count_search(query)

    return results

def get_random_game(banner=None):

    games_collection = get_collection('games')
    pipeline = []

    if banner is not None:
        pipeline.append({'$match': {'banner': banner}})

    pipeline.append({'$sample': {'size': 1}})
    pipeline.append({'$unset': ['_id']})

    cursor = games_collection.aggregate(pipeline)
    try:
        return next(cursor)
    except StopIteration:
        return None

def get_games(conditions=None, sort=None, limit=None, resolution=None, full_results=False, page=None, return_count=False):

    conditions = _game_conditions(conditions, resolution)

    games_collection = get_collection('games')

    projection = {'_id': 0}

    if not full_results:
        projection['resolutions'] = 0

    cursor = games_collection.find(conditions, projection)

    if sort is not None:
        if sort not in SORT_FIELDS:
            raise ValueError(f"Unsupported sort: {sort}")
        sort_keys = [(SORT_FIELDS[sort], -1)]
        if sort != 'id':
            sort_keys.append(('id', -1))
        cursor = cursor.sort(sort_keys)

    query_limit = limit
    if page is not None:
        per_page = config['per_page']
        skip = (page - 1) * per_page
        cursor = cursor.skip(skip)
        query_limit = per_page if limit is None else min(per_page, limit - skip)

    # MongoDB treats a limit of zero as unlimited.
    if page is not None and query_limit <= 0:
        results = []
    else:
        if query_limit is not None:
            cursor = cursor.limit(query_limit)
        results = cursor.to_list()

    if return_count:
        return results, count_games(conditions, limit=limit)

    return results

def get_game(id):
    games_collection = get_collection('games')

    result = games_collection.find_one({'id': id}, {'_id': 0})
    if not result:
        return None
    result['date'] = result['date'].strftime('%d.%m.%Y')
    return result


def get_file(game_id: int, file_id: int, jar: bool):
    """The game and the file with this dedomil id: its jar, or its other form."""
    game = get_collection('games').find_one({'id': game_id}, {'_id': 0})
    if not game:
        return None

    for models in (game.get('resolutions') or {}).values():
        if not isinstance(models, dict):
            continue
        for files in models.values():
            if not isinstance(files, list):
                continue
            for file in files:
                if not isinstance(file, dict) or file.get('id') != file_id:
                    continue
                if (file.get('type') == 'jar') == jar:
                    return game, file
    return None


def record_download(game_id: int, file_id: int, client: str,
                    window_minutes: int = 10) -> bool:
    """Count one download per client and file, ignoring repeats in the window."""
    events = get_collection('download_events')
    now = utcnow()
    since = now - timedelta(minutes=window_minutes)

    if events.find_one({'client': client, 'file_id': file_id,
                        'at': {'$gte': since}}, {'_id': 1}):
        return False

    events.insert_one({'game_id': game_id, 'file_id': file_id,
                       'client': client, 'at': now})
    try:
        get_collection('games').update_one({'id': game_id}, {'$inc': {'downloads': 1}})
    except WriteError:
        # A catalogue that has not run migrate-catalogue stores downloads as
        # text: the count stays stale, but the phone still gets the file.
        pass
    return True

# Derived from the games collection, which can gain rows between restarts:
# a short TTL instead of Wunderland's cache-until-restart. See spec D6.
@ttl_cache(300)
def get_vendors():
    vendors = client[MONGO_DB].games.distinct("vendor")
    return sorted(vendor for vendor in vendors if vendor)


@ttl_cache(300)
def get_categories() -> list[dict]:
    """The platform categories, in id order."""
    return get_collection('categories').find({}, {'_id': 0}).sort('id', 1).to_list()


def get_category(category_id: int) -> dict | None:
    return get_collection('categories').find_one({'id': category_id}, {'_id': 0})


def _category_conditions(category_id: int, resolution: str | None = None) -> dict:
    conditions = {'categories': category_id}
    if resolution:
        conditions['category_resolutions'] = f'{category_id}:{resolution}'
    return conditions


def count_category_games(category_id: int, resolution: str | None = None) -> int:
    return get_collection('games').count_documents(
        _category_conditions(category_id, resolution))


def get_category_games(category_id: int, page: int,
                       resolution: str | None = None) -> list[dict]:
    """One page of a category's games, newest first."""
    per_page = config['per_page']
    skip = (page - 1) * per_page
    return get_collection('games').find(
        _category_conditions(category_id, resolution),
        {'_id': 0, 'resolutions': 0},
    ).sort([('date', -1), ('id', -1)]).skip(skip).limit(per_page).to_list()


@ttl_cache(300)
def get_vendor_totals():
    """Vendors by their games' total downloads, largest first."""
    pipeline = [
        {'$match': {'vendor': {'$type': 'string', '$ne': ''}}},
        {'$group': {
            '_id': '$vendor',
            'downloads': {'$sum': {
                '$convert': {'input': '$downloads', 'to': 'long',
                             'onError': 0, 'onNull': 0}}},
        }},
        {'$project': {'_id': 0, 'vendor': '$_id', 'downloads': 1}},
        {'$sort': {'downloads': -1, 'vendor': 1}},
    ]
    return get_collection('games').aggregate(pipeline).to_list()


@ttl_cache(300)
def get_sitemap_games():
    """Every game's id, date and resolution names, without the file lists."""
    pipeline = [
        {'$project': {'_id': 0, 'id': 1, 'date': 1,
                      'resolutions': {'$map': {
                          'input': {'$objectToArray': {'$ifNull': ['$resolutions', {}]}},
                          'as': 'r', 'in': '$$r.k'}}}},
        {'$sort': {'id': 1}},
    ]
    return [
        {'id': game['id'],
         'date': game['date'] if isinstance(game.get('date'), datetime) else None,
         'resolutions': game.get('resolutions') or []}
        for game in get_collection('games').aggregate(pipeline)
    ]


@ttl_cache(300)
def resolution_name(resolution_id: int) -> str | None:
    """The name dedomil's numeric resolution id stands for."""
    document = get_collection('resolution_ids').find_one(
        {'id': resolution_id}, {'_id': 0, 'name': 1})
    return document['name'] if document else None


@ttl_cache(300)
def vendor_name(vendor_id: int) -> str | None:
    """The name dedomil's numeric vendor id stands for."""
    document = get_collection('vendor_ids').find_one(
        {'id': vendor_id}, {'_id': 0, 'name': 1})
    return document['name'] if document else None


@ttl_cache(300)
def get_resolutions():
    games_collection = get_collection('games')

    # Use aggregation to extract resolution keys server-side for better performance
    # Pipeline: convert resolutions object to array, unwind, collect unique keys
    pipeline = [
        {'$project': {'resArray': {'$objectToArray': '$resolutions'}}},
        {'$unwind': {'path': '$resArray'}},
        {'$group': {'_id': None, 'keys': {'$addToSet': '$resArray.k'}}},
        {'$project': {'_id': 0, 'keys': 1}}
    ]

    cursor = games_collection.aggregate(pipeline)
    try:
        doc = next(cursor)
        keys = doc.get('keys', [])
    except StopIteration:
        keys = []

    return sorted(keys)
