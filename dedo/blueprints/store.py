import io
import math
import os
from xml.etree import ElementTree as ET

from flask import (Blueprint, Response, abort, redirect, render_template, request,
                   send_file, send_from_directory, url_for)

from .. import db, downloads, helpers
from ..config import CONTENT_DIR, config

store = Blueprint('store', __name__)

SEARCH_MIN_LENGTH = 3
SEARCH_MAX_LENGTH = 25

# dedomil's home-menu order, which its numeric ids do not follow.
CATEGORY_ORDER = ('Nokia', 'SonyEricsson', 'LG', 'Motorola', 'Samsung',
                  'BlackBerry', 'Alcatel', 'Amoi', 'ZTE', 'Panasonic',
                  'N-Gage', 'Win Mobile')


def _category_sort_key(category):
    name = category.get('name')
    position = (CATEGORY_ORDER.index(name)
                if name in CATEGORY_ORDER else len(CATEGORY_ORDER))
    return (position, category['id'])


def _clean_search(query):
    """Strip and cap a query, or None when it is shorter than the minimum."""
    query = (query or '').strip()[:SEARCH_MAX_LENGTH]
    return query if len(query) >= SEARCH_MIN_LENGTH else None


def _search_form(text=None):
    return render_template(
        "search.html", text=text,
        last_found=db.get_last_found(),
        today=db.count_searches_today())


def _game_or_404(id):
    game = db.get_game(id)
    if game is None:
        abort(404)
    return game


def _category_or_404(cid):
    category = db.get_category(cid)
    if category is None:
        abort(404)
    return category


def _named_resolution(resolution):
    """dedomil's numeric resolution id as a name; None when not all digits."""
    if resolution is None or not (resolution.isascii() and resolution.isdigit()):
        return None
    name = db.resolution_name(int(resolution))
    if name is None:
        abort(404)
    return name


def _filter_game_to_category(game, cid, resolution=None):
    """The game with only the files that belong to the category, or None."""
    resolutions = game.get('resolutions') or {}
    if resolution is not None and resolution not in resolutions:
        return None

    names = [resolution] if resolution is not None else list(resolutions)
    filtered = {}
    for name in names:
        models = resolutions.get(name) or {}
        kept_models = {}
        for model, files in models.items():
            if not isinstance(files, list):
                continue
            kept = [file for file in files
                    if isinstance(file, dict)
                    and cid in (file.get('categories') or [])]
            if kept:
                kept_models[model] = kept
        if kept_models:
            filtered[name] = kept_models

    if not filtered:
        return None
    return {**game, 'resolutions': filtered}


def _category_listing(category, resolution, page, endpoint):
    """One page of a category's games, filtered to a resolution when given."""
    cid = category['id']
    page = page if page is not None else 1
    total = db.count_category_games(cid, resolution)
    args = {'cid': cid}
    if resolution is not None:
        args['resolution'] = resolution

    results, pages, redirect_response = helpers.paginate(
        page, total, lambda number: db.get_category_games(cid, number, resolution),
        endpoint, config['per_page'], args)
    if redirect_response:
        return redirect_response

    title = f"{category['name']} Games"
    if resolution is not None:
        title += f" - {resolution}"
    description = f"Free mobile games for {category['name']}"
    if resolution is not None:
        description += f" {resolution}"
    description += "."

    return render_template("list.html", endpoint=endpoint, results=results,
                           text=title, title=title, description=description,
                           pages=pages, url_args=args, category_id=cid,
                           resolution=resolution)


@store.route("/")
def root():
    return redirect(url_for('store.games'), code=301)


@store.route("/games")
def games():

    random_game = db.get_random_game(banner=True)
    categories = sorted(db.get_categories(), key=_category_sort_key)

    return render_template("index.html", random_game=random_game,
                           categories=categories)


@store.route("/games/<int:id>/screens")
def game_resolutions(id):

    game = _game_or_404(id)

    return render_template("resolutions.html", game=game)


@store.route("/games/<int:id>")
@store.route("/games/<int:id>/screen/<resolution>")
def game_resolution(id, resolution=None):

    named = _named_resolution(resolution)
    if named is not None:
        return redirect(url_for('store.game_resolution', id=id,
                                resolution=named), code=301)

    game = _game_or_404(id)

    if resolution is not None and resolution not in game['resolutions']:
        abort(404)

    helpers.attach_file_sizes(game, resolution=resolution)

    return render_template("game.html", game=game, resolution=resolution)


@store.route("/games/<int:id>/category/<int:cid>")
@store.route("/games/<int:id>/category/<int:cid>/screen/<resolution>")
def game_category(id, cid, resolution=None):

    named = _named_resolution(resolution)
    if named is not None:
        return redirect(url_for('store.game_category', id=id, cid=cid,
                                resolution=named), code=301)

    _category_or_404(cid)
    game = _game_or_404(id)
    game = _filter_game_to_category(game, cid, resolution)
    if game is None:
        abort(404)

    helpers.attach_file_sizes(game, resolution=resolution)

    return render_template("game.html", game=game, resolution=resolution)


def _download_response(id, file_id, jar):
    found = db.get_file(id, file_id, jar)
    if found is None:
        abort(404)

    _, file = found
    filename = file.get('filename')
    path = helpers.get_content_path(filename) if filename else None
    if not path or not os.path.isfile(path):
        abort(404)

    if request.method != 'HEAD':
        client = downloads.client_key(
            request.remote_addr or '', request.user_agent.string or '',
            db.get_download_salt())
        db.record_download(id, file_id, client)

    mimetype = downloads.DOWNLOAD_TYPES.get(os.path.splitext(filename)[1].lower())

    if file.get('type') == 'jad':
        jar_file = db.get_file(id, file_id, jar=True)
        jar_size = (helpers.file_size(jar_file[1].get('filename'))
                    if jar_file else None)
        jar_url = helpers.canonical_url_for(
            'store.download_jar', id=id, file_id=file_id)
        with open(path, 'rb') as source:
            data = downloads.rewrite_jad(source.read(), jar_url, jar_size or None)
        return send_file(io.BytesIO(data), mimetype=mimetype,
                         as_attachment=True, download_name=filename)

    return send_from_directory(os.path.join(CONTENT_DIR, 'files'), filename,
                               mimetype=mimetype, as_attachment=True,
                               download_name=filename)


@store.route("/games/<int:id>/download/<int:file_id>")
def download(id, file_id):
    return _download_response(id, file_id, jar=False)


@store.route("/games/<int:id>/download-jar/<int:file_id>")
def download_jar(id, file_id):
    return _download_response(id, file_id, jar=True)


@store.route("/games/search", methods=['GET', 'POST'])
def search():

    if request.method == 'GET':
        query = request.args.get('q')
        if query:
            query = _clean_search(query)
            if query is None:
                return redirect(url_for('store.search', text="At least 3 characters!"))
            page = request.args.get('page', type=int)
            return _search_results(query, 1 if page is None else page,
                                   request.endpoint, {'q': query})
        return _search_form(request.args.get('text'))

    query = _clean_search(request.form.get('q'))

    if query is None:
        return redirect(url_for('store.search', text="At least 3 characters!"))

    # Only searches typed into the form are remembered: links to results,
    # "Last found" ones included, are followed by crawlers and reloaded.
    if db.count_search(query):
        db.log_search(query)

    # A slash cannot be a path segment, so those queries use the query form.
    if '/' in query:
        return redirect(url_for('store.search', q=query, page=1))

    return redirect(url_for('store.search_query', query=query, page=1))


def _search_results(query, page, endpoint, url_args):
    total = db.count_search(query)

    if not total:
        return redirect(url_for('store.search', text="No matches found!"))

    results, pages, redirect_response = helpers.paginate(
        page, total, lambda number: db.search(query, page=number, sort='date'),
        endpoint, config['per_page'], url_args)
    if redirect_response:
        return redirect_response

    return render_template("search_results.html", results=results, query=query,
                           endpoint=endpoint, url_args=url_args, pages=pages)


@store.route("/games/search/<query>")
@store.route("/games/search/<query>/page/<int(signed=True):page>")
def search_query(query, page=None):

    query = _clean_search(query)
    if query is None:
        return redirect(url_for('store.search', text="At least 3 characters!"))

    page = page if page is not None else 1
    return _search_results(query, page, request.endpoint, {'query': query})


@store.route("/games/top")
@store.route("/games/top/page/<int(signed=True):page>")
def top_games(page=None):

    page = page if page is not None else 1
    total = db.count_games(limit=50)

    if not total:
        return redirect(url_for('store.root'))

    results, pages, redirect_response = helpers.paginate(
        page, total, lambda page: db.get_top_games(page),
        request.endpoint, config['per_page'])
    if redirect_response:
        return redirect_response

    return render_template("list.html", endpoint=request.endpoint, results=results, text="TOP 50 games", description="The 50 most downloaded free mobile games.", pages=pages, count_field='downloads', top_view='all')


@store.route("/games/top/month")
@store.route("/games/top/month/page/<int(signed=True):page>")
def top_month(page=None):

    page = page if page is not None else 1
    total = db.count_top_month(limit=50)
    results, pages, redirect_response = helpers.paginate(
        page, total, lambda page: db.get_top_month(page),
        request.endpoint, config['per_page'])
    if redirect_response:
        return redirect_response

    notice = None if total else "No downloads in the last 30 days yet."

    return render_template("list.html", endpoint=request.endpoint, results=results, text="TOP 50 games", description="The 50 most downloaded free mobile games this month.", pages=pages, count_field='period_downloads', top_view='month', notice=notice)


@store.route("/games/top/all")
@store.route("/games/top/all/page/<int(signed=True):page>")
def top_all_legacy(page=None):
    page = page if page is not None else 1
    args = {'page': page} if page > 1 else {}
    return redirect(url_for('store.top_games', **args), code=301)


@store.route("/games/latest")
def latest_games():

    results = db.get_games(sort='id', limit=15)

    pages = helpers.generate_pages(page=1, total_pages=1)

    return render_template("list.html", endpoint=request.endpoint, results=results, text="Latest games", description="The 15 newest free mobile games.", pages=pages)


@store.route("/games/vendors")
@store.route("/games/vendors/page/<int(signed=True):page>")
def vendors(page=None):

    page = page if page is not None else 1
    results = db.get_vendor_totals()
    total = len(results)

    if not total:
        return redirect(url_for('store.root'))

    per_page = config['per_page']

    def fetch(page_number):
        first_index = (page_number - 1) * per_page
        return results[first_index:first_index + per_page]

    paged_results, pages, redirect_response = helpers.paginate(
        page, total, fetch, request.endpoint, per_page)
    if redirect_response:
        return redirect_response

    return render_template("vendors.html", results=paged_results, text="Latest games", pages=pages)


@store.route("/games/vendor/<vendor>")
@store.route("/games/vendor/<vendor>/page/<int(signed=True):page>")
def vendor_games(vendor, page=None):

    page = page if page is not None else 1
    total = db.count_games(conditions={'vendor': vendor})

    # dedomil addresses vendors numerically. A vendor literally named after
    # the digits (none is today) keeps the direct page.
    if not total and vendor.isascii() and vendor.isdigit():
        name = db.vendor_name(int(vendor))
        if name is None:
            abort(404)
        if '/' in name:
            endpoint, values = 'store.vendor_games_query', {'name': name}
        else:
            endpoint, values = 'store.vendor_games', {'vendor': name}
        if page > 1:
            values['page'] = page
        return redirect(url_for(endpoint, **values), code=301)

    if not total:
        abort(404)

    results, pages, redirect_response = helpers.paginate(
        page, total, lambda page: db.get_games(conditions={'vendor': vendor}, sort='date', page=page),
        request.endpoint, config['per_page'], {'vendor': vendor})
    if redirect_response:
        return redirect_response

    return render_template("list.html", endpoint=request.endpoint, results=results, text=vendor, title=f"Games by {vendor}", description=f"Free mobile games by {vendor}.", url_args={'vendor': vendor}, pages=pages)


@store.route("/games/vendor")
def vendor_games_query():
    """Vendor names containing a slash cannot be a single path segment."""

    vendor = request.args.get('name')

    if not vendor:
        return redirect(url_for('store.vendors'))

    page = request.args.get('page', type=int)
    page = 1 if page is None else page
    total = db.count_games(conditions={'vendor': vendor})

    if not total:
        abort(404)

    results, pages, redirect_response = helpers.paginate(
        page, total, lambda page: db.get_games(conditions={'vendor': vendor}, sort='date', page=page),
        request.endpoint, config['per_page'], {'name': vendor})
    if redirect_response:
        return redirect_response

    return render_template("list.html", endpoint=request.endpoint, results=results, text=vendor, title=f"Games by {vendor}", description=f"Free mobile games by {vendor}.", url_args={'name': vendor}, pages=pages)


@store.route("/games/screens")
def games_resolutions():

    resolutions = db.get_resolutions()

    return render_template("resolutions_list.html", resolutions=resolutions)


@store.route("/games/screen/<resolution>")
@store.route("/games/screen/<resolution>/page/<int(signed=True):page>")
def resolution_games(resolution, page=None):

    named = _named_resolution(resolution)
    if named is not None:
        values = {'resolution': named}
        if page and page > 1:
            values['page'] = page
        return redirect(url_for('store.resolution_games', **values), code=301)

    # The database lookup uses dot notation for resolution keys.
    if '.' in resolution:
        abort(404)

    page = page if page is not None else 1
    total = db.count_games(resolution=resolution)

    if not total:
        abort(404)

    results, pages, redirect_response = helpers.paginate(
        page, total, lambda page: db.get_games(resolution=resolution, page=page),
        request.endpoint, config['per_page'], {'resolution': resolution})
    if redirect_response:
        return redirect_response

    return render_template("list.html", endpoint=request.endpoint, results=results, text=f"{resolution} games", description=f"Free mobile games for {resolution} screens.", url_args={'resolution': resolution}, pages=pages)


@store.route("/games/category/<int:cid>")
@store.route("/games/category/<int:cid>/page/<int(signed=True):page>")
def category(cid, page=None):

    category = _category_or_404(cid)

    if category.get('lists_games'):
        return _category_listing(category, None, page, request.endpoint)

    if page is not None:
        abort(404)

    return render_template("category.html", category=category)


@store.route("/games/category/<int:cid>/all")
@store.route("/games/category/<int:cid>/all/page/<int(signed=True):page>")
def category_all(cid, page=None):

    category = _category_or_404(cid)
    return _category_listing(category, None, page, request.endpoint)


@store.route("/games/category/<int:cid>/screen/<resolution>")
@store.route("/games/category/<int:cid>/screen/<resolution>/page/<int(signed=True):page>")
def category_resolution(cid, resolution, page=None):

    named = _named_resolution(resolution)
    if named is not None:
        values = {'cid': cid, 'resolution': named}
        if page and page > 1:
            values['page'] = page
        return redirect(url_for('store.category_resolution', **values), code=301)

    category = _category_or_404(cid)
    if resolution not in (category.get('resolutions') or []):
        abort(404)
    return _category_listing(category, resolution, page, request.endpoint)


@store.route("/games/browse")
@store.route("/games/browse/page/<int(signed=True):page>")
def browse_games(page=None):

    page = page if page is not None else 1
    total = db.count_games()

    if not total:
        return redirect(url_for('store.root'))

    results, pages, redirect_response = helpers.paginate(
        page, total, lambda page: db.get_games(page=page),
        request.endpoint, config['per_page'])
    if redirect_response:
        return redirect_response

    return render_template("list.html", endpoint=request.endpoint, results=results, text="All games", description="Every free mobile game in the catalogue.", pages=pages)


SITEMAP_URLS_PER_FILE = 25000
SITEMAP_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"


def _sitemap_entries():
    """(absolute URL, lastmod) for every page worth indexing, in a stable order."""
    url = helpers.canonical_url_for
    entries = [(url(endpoint), None) for endpoint in (
        'store.games', 'store.top_games', 'store.top_month', 'store.latest_games',
        'store.browse_games', 'store.vendors', 'store.games_resolutions')]

    for vendor in db.get_vendors():
        if '/' in vendor:
            entries.append((url('store.vendor_games_query', name=vendor), None))
        else:
            entries.append((url('store.vendor_games', vendor=vendor), None))

    for resolution in db.get_resolutions():
        if '.' not in resolution and '/' not in resolution:
            entries.append((url('store.resolution_games', resolution=resolution), None))

    for category in db.get_categories():
        cid = category['id']
        entries.append((url('store.category', cid=cid), None))
        entries.append((url('store.category_all', cid=cid), None))
        for resolution in category.get('resolutions') or []:
            entries.append((url('store.category_resolution', cid=cid,
                                resolution=resolution), None))

    for game in db.get_sitemap_games():
        lastmod = game['date']
        entries.append((url('store.game_resolutions', id=game['id']), lastmod))
        entries.append((url('store.game_resolution', id=game['id']), lastmod))
        for resolution in game['resolutions']:
            if '/' not in resolution:
                entries.append((url('store.game_resolution', id=game['id'], resolution=resolution), lastmod))
    return entries


def _xml_response(root):
    ET.indent(root)
    body = ET.tostring(root, encoding='unicode', xml_declaration=False)
    return Response('<?xml version="1.0" encoding="UTF-8"?>\n' + body + '\n',
                    mimetype='application/xml')


@store.route("/sitemap.xml")
def sitemap():
    parts = math.ceil(len(_sitemap_entries()) / SITEMAP_URLS_PER_FILE)
    root = ET.Element('sitemapindex', xmlns=SITEMAP_NS)
    for part in range(1, parts + 1):
        ET.SubElement(ET.SubElement(root, 'sitemap'), 'loc').text = \
            helpers.canonical_url_for('store.sitemap_part', part=part)
    return _xml_response(root)


@store.route("/sitemap/<int:part>.xml")
def sitemap_part(part):
    entries = _sitemap_entries()
    start = (part - 1) * SITEMAP_URLS_PER_FILE
    if part < 1 or start >= len(entries):
        abort(404)
    root = ET.Element('urlset', xmlns=SITEMAP_NS)
    for loc, lastmod in entries[start:start + SITEMAP_URLS_PER_FILE]:
        element = ET.SubElement(root, 'url')
        ET.SubElement(element, 'loc').text = loc
        if lastmod is not None:
            ET.SubElement(element, 'lastmod').text = lastmod.strftime('%Y-%m-%d')
    return _xml_response(root)
