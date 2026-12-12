#!/usr/bin/env python3
"""Scrape the site structure that only dedomil.net knows.

dedomil's PHP pages carry data the bundled BSON dump does not: platform
categories, the numeric resolution and vendor ids, and which file belongs to
which category.  This script crawls the live site once, caches every fetched
page on disk, and writes two committed JSON files:

    db/dedomil/site.json             resolutions, vendors and categories
    db/dedomil/file_categories.json  file id -> category ids

Run it from the repo root:

    python -I tools/scrape_dedomil.py \
        --dump db/dump/dedomil/games.bson --out db/dedomil

The fetcher waits --delay seconds between requests (1.0 by default), retries a
failed request three times with backoff, and resumes from the cache directory,
so an interrupted crawl loses at most the request that was in flight.
"""

import argparse
import hashlib
import json
import re
import sys
import time
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from bson import decode_file_iter

USER_AGENT = 'DedoMirror/1.0'
DEFAULT_BASE = 'http://dedomil.net'
CATEGORY_IDS = range(1, 14)

RESOLUTION_HREF = re.compile(r'/games/(?:category/\d+/)?screen/(\d+)(?:/|$)')
RESOLUTION_TEXT = re.compile(r'^\d+x\d+$')
GAME_HREF = re.compile(r'/games/(\d+)/category/')
DOWNLOAD_HREF = re.compile(r'/download(?:-jar)?/(\d+)(?:[?#/]|$)')
VENDOR_HREF = re.compile(r'/games/vendor/(\d+)/page/\d+(?:[?#]|$)')
PAGE_HREF = re.compile(r'/page/(\d+)')
FILE_ID = re.compile(r'/download(?:-jar)?/(\d+)$')
TITLE_NAME = re.compile(r'^Download\s+(.+)\s+Games\s+Java Game\b')


class _Document(HTMLParser):
    """Collect anchors, the title and the text of classed blocks."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.anchors = []
        self.title = ''
        self.blocks = {}
        self._anchor = None
        self._anchor_text = []
        self._in_title = False
        self._title_text = []
        self._blocks = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'a':
            self._anchor = attrs.get('href', '')
            self._anchor_text = []
        elif tag == 'title':
            self._in_title = True
        elif tag == 'br':
            self._append(' ')
        elif tag == 'div':
            self._blocks.append((attrs.get('class'), []))

    def handle_endtag(self, tag):
        if tag == 'a' and self._anchor is not None:
            text = ' '.join(''.join(self._anchor_text).split())
            self.anchors.append((self._anchor, text))
            self._anchor = None
        elif tag == 'title':
            self._in_title = False
            self.title = ' '.join(''.join(self._title_text).split())
        elif tag == 'div' and self._blocks:
            name, parts = self._blocks.pop()
            text = ' '.join(''.join(parts).split())
            if name and text:
                self.blocks.setdefault(name, text)

    def handle_data(self, data):
        if self._anchor is not None:
            self._anchor_text.append(data)
        if self._in_title:
            self._title_text.append(data)
        self._append(data)

    def _append(self, data):
        for _, parts in self._blocks:
            parts.append(data)


def _document(html):
    parser = _Document()
    parser.feed(html)
    parser.close()
    return parser


def _last_page(html):
    pages = [int(number) for number in PAGE_HREF.findall(html)]
    return max(pages, default=1)


def parse_resolution_links(html):
    """Return {resolution_id: 'WxH'} in page order."""
    resolutions = {}
    for href, text in _document(html).anchors:
        match = RESOLUTION_HREF.search(href)
        if match and RESOLUTION_TEXT.match(text):
            resolutions.setdefault(int(match.group(1)), text)
    return resolutions


def parse_category_page(html, category_id):
    """Return one category's name, note, resolutions and listing kind."""
    document = _document(html)
    match = TITLE_NAME.match(document.title)
    name = match.group(1) if match else ''
    if not name:
        name = document.blocks.get('NHRY', '').removesuffix(' Games')
    game_link = re.compile(rf'/games/\d+/category/{category_id}(?:/|$)')
    lists_games = any(
        game_link.search(href) and text
        for href, text in document.anchors
    )
    return {
        'id': category_id,
        'name': name,
        'note': document.blocks.get('info_NHIER') or None,
        'resolution_ids': list(parse_resolution_links(html)),
        'lists_games': lists_games,
    }


def parse_listing(html):
    """Return the game ids on a listing page (sorted) and its last page."""
    games = []
    seen = set()
    for href, _ in _document(html).anchors:
        match = GAME_HREF.search(href)
        if match:
            game_id = int(match.group(1))
            if game_id not in seen:
                seen.add(game_id)
                games.append(game_id)
    return sorted(games), _last_page(html)


def parse_download_ids(html):
    """Return the file ids an HTML page links as downloads."""
    return {
        int(match.group(1))
        for href, _ in _document(html).anchors
        if (match := DOWNLOAD_HREF.search(href))
    }


def parse_vendor_page(html):
    """Return [(vendor_id, name)] in page order."""
    vendors = []
    seen = set()
    for href, text in _document(html).anchors:
        match = VENDOR_HREF.search(href)
        if match and text:
            vendor_id = int(match.group(1))
            if vendor_id not in seen:
                seen.add(vendor_id)
                vendors.append((vendor_id, text))
    return vendors


def parse_vendor_name(html):
    """Return the vendor name from one vendor page's title."""
    match = TITLE_NAME.match(_document(html).title)
    return match.group(1) if match else None


class Fetcher:
    """Fetch dedomil pages politely, with a disk cache and retries."""

    def __init__(self, base, cache_dir, delay):
        self.base = base.rstrip('/')
        self.cache_dir = Path(cache_dir)
        self.delay = delay
        self.skipped = []
        self.fetched = 0
        self._last_request = 0.0

    def get(self, path):
        """Return the page at base + path, or None when it cannot be fetched."""
        url = self.base + path if path.startswith('/') else f'{self.base}/{path}'
        cached = self._cache_path(path)
        if cached.exists():
            return cached.read_text(encoding='utf-8')

        wait = self._last_request + self.delay - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        for attempt in range(3):
            try:
                request = Request(url, headers={'User-Agent': USER_AGENT})
                with urlopen(request, timeout=60) as response:
                    charset = response.headers.get_content_charset() or 'utf-8'
                    text = response.read().decode(charset, 'replace')
                break
            except HTTPError as error:
                self._last_request = time.monotonic()
                if error.code == 404:
                    print(f'  skip 404: {url}')
                    self.skipped.append(url)
                    return None
                if attempt == 2:
                    print(f'  skip after {error.code}: {url}')
                    self.skipped.append(url)
                    return None
            except (URLError, TimeoutError, OSError) as error:
                self._last_request = time.monotonic()
                if attempt == 2:
                    print(f'  skip {error.__class__.__name__}: {url}')
                    self.skipped.append(url)
                    return None
            time.sleep(self.delay * (2 ** attempt))
        else:  # pragma: no cover - the loop either breaks or returns
            self.skipped.append(url)
            return None

        self._last_request = time.monotonic()
        self.fetched += 1
        cached.parent.mkdir(parents=True, exist_ok=True)
        # Write through a temporary name and rename, so a hard stop can never
        # leave a truncated page that looks like a finished cache entry.
        temporary = cached.with_suffix(cached.suffix + '.tmp')
        temporary.write_text(text, encoding='utf-8')
        temporary.replace(cached)
        if self.fetched % 100 == 0:
            print(f'  fetched {self.fetched} pages')
        return text

    def _cache_path(self, path):
        parsed = urlsplit(path)
        name = parsed.path.strip('/') or 'root'
        if parsed.query:
            digest = hashlib.sha1(parsed.query.encode('utf-8')).hexdigest()[:8]
            name += '~' + digest
        parts = [part for part in name.split('/') if part not in ('', '.', '..')]
        return self.cache_dir.joinpath(*parts).with_name(parts[-1] + '.html')


class Scraper:
    def __init__(self, fetcher, dump, out):
        self.fetcher = fetcher
        self.dump = Path(dump)
        self.out = Path(out)
        self.resolutions = {}
        self.vendors = {}
        self.categories = []
        self.triples = set()
        self.files = {}
        self.games = {}

    def run(self):
        self.load_dump()
        self.scrape_resolutions()
        self.scrape_categories()
        self.scrape_vendors()
        self.scrape_listings()
        self.assign_files()
        self.write()

    def load_dump(self):
        print(f'Reading {self.dump}')
        with open(self.dump, 'rb') as source:
            for game in decode_file_iter(source):
                game_id = game.get('id')
                if isinstance(game_id, int):
                    self.games[game_id] = game

    def scrape_resolutions(self):
        print('Scraping resolutions')
        self._add_resolutions(self.fetcher.get('/games/screens'))

    def _add_resolutions(self, html):
        if html:
            for resolution_id, name in parse_resolution_links(html).items():
                self.resolutions.setdefault(resolution_id, name)

    def scrape_categories(self):
        print('Scraping categories')
        for category_id in CATEGORY_IDS:
            html = self.fetcher.get(f'/games/category/{category_id}')
            if not html:
                continue
            self._add_resolutions(html)
            category = parse_category_page(html, category_id)
            self.categories.append(category)
            print(f'  category {category_id}: {category["name"]}')

    def scrape_vendors(self):
        print('Scraping vendors')
        first = self.fetcher.get('/games/vendors/page/1')
        if not first:
            return
        last = _last_page(first)
        print(f'  {last} pages')
        for page in range(1, last + 1):
            html = first if page == 1 else self.fetcher.get(f'/games/vendors/page/{page}')
            if html:
                for vendor_id, name in parse_vendor_page(html):
                    self.vendors.setdefault(vendor_id, name)
        # dedomil's vendor list stops after the ~500th vendor while its pager
        # still counts every vendor row; the per-id pages remain reachable.
        bound = last * 10 + 50
        print(f'  filling vendor ids 1..{bound}')
        for vendor_id in range(1, bound + 1):
            if vendor_id in self.vendors:
                continue
            html = self.fetcher.get(f'/games/vendor/{vendor_id}/page/1')
            if html:
                name = parse_vendor_name(html)
                if name:
                    self.vendors[vendor_id] = name

    def scrape_listings(self):
        print('Scraping category listings')
        for category in self.categories:
            if category['lists_games']:
                self._add_listing(
                    f'/games/category/{category["id"]}/all',
                    category['id'],
                    None,
                )
            else:
                for resolution_id in category['resolution_ids']:
                    name = self.resolutions.get(resolution_id)
                    if not name:
                        continue
                    self._add_listing(
                        f'/games/category/{category["id"]}/screen/{resolution_id}',
                        category['id'],
                        name,
                    )
        print(f'  {len(self.triples)} game/category/resolution triples')

    def _add_listing(self, prefix, category_id, resolution):
        first = self.fetcher.get(f'{prefix}/page/1')
        if not first:
            return
        games, last = parse_listing(first)
        for game_id in games:
            self.triples.add((game_id, category_id, resolution))
        for page in range(2, last + 1):
            html = self.fetcher.get(f'{prefix}/page/{page}')
            if not html:
                continue
            games, _ = parse_listing(html)
            for game_id in games:
                self.triples.add((game_id, category_id, resolution))

    def assign_files(self):
        print('Assigning files to categories')
        grouped = {}
        for game_id, category_id, resolution in self.triples:
            grouped.setdefault((game_id, category_id), []).append(resolution)

        ambiguous = 0
        for (game_id, category_id), resolutions in grouped.items():
            game = self.games.get(game_id)
            if not game:
                continue
            pending = []
            for resolution in resolutions:
                if resolution is None:
                    pending.append(None)
                    continue
                models = self._models(game, resolution)
                if len(models) == 1:
                    self._tag(self._file_ids(models), category_id)
                elif models:
                    pending.append(resolution)
            if not pending:
                continue
            # The unfiltered category page lists every file of the brand for
            # the game.  Fetching it once per (game, category) finds the same
            # ids the per-resolution pages would, with far fewer requests.
            html = self.fetcher.get(f'/games/{game_id}/category/{category_id}')
            if not html:
                continue
            ambiguous += 1
            found = parse_download_ids(html)
            if None in pending:
                self._tag(found, category_id)
            for resolution in pending:
                if resolution is not None:
                    self._tag(found & self._file_ids(self._models(game, resolution)),
                              category_id)
        print(f'  fetched {ambiguous} filtered game pages')

    def _models(self, game, resolution):
        resolutions = game.get('resolutions') or {}
        return resolutions.get(resolution) or {}

    def _file_ids(self, models):
        ids = set()
        for files in models.values():
            for file in files:
                match = FILE_ID.search(file.get('link') or '')
                if match:
                    ids.add(int(match.group(1)))
        return ids

    def _tag(self, file_ids, category_id):
        for file_id in file_ids:
            self.files.setdefault(file_id, set()).add(category_id)

    def write(self):
        self.out.mkdir(parents=True, exist_ok=True)
        site = {
            'scraped_at': date.today().isoformat(),
            'resolutions': {str(key): value for key, value in self.resolutions.items()},
            'vendors': {str(key): value for key, value in self.vendors.items()},
            'categories': [
                {
                    'id': category['id'],
                    'name': category['name'],
                    'note': category['note'],
                    'resolutions': [
                        self.resolutions[resolution_id]
                        for resolution_id in category['resolution_ids']
                        if resolution_id in self.resolutions
                    ],
                    'lists_games': category['lists_games'],
                }
                for category in self.categories
            ],
        }
        file_categories = {
            str(file_id): sorted(category_ids)
            for file_id, category_ids in sorted(self.files.items())
        }
        self._write('site.json', site)
        self._write('file_categories.json', file_categories)
        print(f'Wrote {len(site["resolutions"])} resolutions, '
              f'{len(site["vendors"])} vendors, {len(site["categories"])} categories, '
              f'{len(file_categories)} file categories')

    def _write(self, name, data):
        path = self.out / name
        with open(path, 'w', encoding='utf-8') as destination:
            json.dump(data, destination, indent=2, ensure_ascii=False)
            destination.write('\n')

    def report(self):
        skipped = self.fetcher.skipped
        if not skipped:
            print('No skipped URLs.')
            return
        print(f'Skipped {len(skipped)} URLs:')
        for url in skipped:
            print(f'  {url}')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dump', default='db/dump/dedomil/games.bson')
    parser.add_argument('--out', default='db/dedomil')
    parser.add_argument('--delay', type=float, default=1.0)
    parser.add_argument('--cache', default='tools/.scrape-cache')
    parser.add_argument('--base', default=DEFAULT_BASE)
    args = parser.parse_args(argv)

    fetcher = Fetcher(args.base, args.cache, args.delay)
    scraper = Scraper(fetcher, args.dump, args.out)
    try:
        scraper.run()
    finally:
        scraper.report()
    return 0


if __name__ == '__main__':
    sys.exit(main())
