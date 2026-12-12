# Dedomil Parity Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close every user-facing gap between Dedo and the live dedomil.net, so Dedo can take over dedomil's traffic and keep working once dedomil.net goes away.

**Architecture:** The bundled dump already holds every game, file and image. What it lacks is site structure that only exists on the live site (platform categories, numeric resolution and vendor ids) and behaviour dedomil implements in PHP (JAD rewriting, download counting, monthly top, search history). A one-off stdlib scraper captures the missing structure into committed JSON under `db/dedomil/`; a `flask import-dedomil` command loads it, and the new routes and pages read it from MongoDB.

**Tech Stack:** Python 3.14, Flask 3.1.3, pymongo 4.16.0 (its `bson` module also reads the dump), Jinja2, MongoDB 9.0. Scraper uses only the standard library (`urllib.request`, `html.parser`).

**Spec:** The "Findings" section below. There is no separate spec: it was written from a crawl of dedomil.net on 2026-12-12 and a read of `db/dump/dedomil/games.bson` (8,468 games).

## Findings

What dedomil.net has and Dedo does not, in priority order. "Live" means observed on dedomil.net on 2026-12-12.

| # | Gap | Live behaviour | Dedo today | Task |
|---|-----|----------------|------------|------|
| 1 | **JAD rewriting** | `GET /games/417/download/49969` serves the JAD with `MIDlet-Jar-URL: http://dedomil.net/games/417/download-jar/49969`, `Content-Disposition: attachment; filename="…jad"`. | Serves the raw JAD from `/static/content/files/`. Its `MIDlet-Jar-URL` points at dedomil.net or at a bare filename, so OTA installs break once dedomil is gone. | 2 |
| 2 | **Download URLs and counting** | `/games/<id>/download/<file_id>` (JAD or single file) and `/games/<id>/download-jar/<file_id>`. Counts grow (game 417: 63,867 in the dump, 70,383 live). | Links straight to static files. Counts frozen. File ids are only inside each file's `link`. `downloads` is a string. | 1, 2 |
| 3 | **Top: Month vs All Time** | `/games/top/page/N` = month, `/games/top/all/page/N` = all time, "View as: Month \| All Time", each row shows `111 602x`. | One all-time list, no counts. | 3 |
| 4 | **Vendors by popularity** | Vendors sorted by total downloads, each with `70 111 277x`; vendor pages and search results sorted newest first. Numeric vendor URLs `/games/vendor/1/page/1`. | Alphabetical, no counts; vendor and search results in natural order. | 4, 8 |
| 5 | **Search extras** | "At least 3 characters!", "Last found:" (20 recent queries, linked), "Today search: 3769". | Message shown but not enforced; no history, no counter. | 5 |
| 6 | **Latest 15** | In the home menu. | Route exists, menu entry commented out. | 4 |
| 7 | **Platform categories** | 13 ids; 12 work: Nokia(1), SonyEricsson(2), Motorola(3), Samsung(4), N-Gage(6), Win Mobile(7), LG(8), BlackBerry(9), Alcatel(10), ZTE(11), Amoi(12), Panasonic(13). Android(5) is a 404. `/games/category/<c>` lists resolutions (N-Gage, Win Mobile list games), `/games/category/<c>/all/page/N`, `/games/category/<c>/screen/<rid>/page/N`, and game pages filtered to that brand's files `/games/<g>/category/<c>[/screen/<rid>]`. Nokia carries a note about zipped Symbian files. Membership is per file: on game 417 at 128x160, category 2 shows only the K500i file (49969). | Absent. The dump has no category data and model names do not reliably name the brand ("Undercover Story 176x220 W810i/K758i"). | 6, 7 |
| 8 | **Numeric ids in URLs** | Resolutions by id (`/games/screen/11`, `/games/5140/screen/11`), vendors by id. Back-links and bookmarks use these. | `WxH` strings and vendor names; numeric URLs 404. | 8 |
| 9 | **Unavailable files** | Android downloads 404 live too. | 3,984 file entries have no `filename` (2,723 of them Android 1920x1080) and render as `href="#"`. | 2 |

Resolution ids seen live (the scraper records the full set): 2 128x128, 3 128x160, 4 240x260, 5 176x208, 6 176x220, 7 208x208, 8 240x320, 9 240x400, 10 240x432, 11 320x240, 12 480x360, 13 320x480, 14 352x416, 15 360x640, 16 480x320, 17 480x800, 20 640x480, 22 360x480, 23 360x400, 24 220x176, 25 120x160, 26 208x320, 27 800x352, 28 130x130, 29 160x128, 31 132x176, 34 320x320, 37 345x800, 38 240x440, 39 480x640, 40 640x200.

Scrape size: 7,885 category listing pages (10 games each), 151 vendor pages, plus one game page per ambiguous (game, category, resolution) triple.

**Deliberately not ported:** the support contact form (`/support.php`, needs mail infrastructure and moderation), the "Online: N" counter (an ad-network widget), ads, analytics, donation links, the "+X new games in the last 7 days" badges (the catalogue is frozen, so they would always be zero), and the Android category (404 live, and its files are missing from the dump). The JSON API stays frozen: no task changes it.

## Global Constraints

- Python 3.14; no new runtime dependencies in `requirements.txt`. The scraper uses the standard library plus `bson` from pymongo.
- The JSON API under `api_prefix` keeps its endpoints and existing fields. Catalogue values normalize with the mandated migrations (`downloads` becomes an integer; file and game category fields are additive), and search results keep their pre-parity insertion order while the HTML results are newest-first.
- Existing Dedo URLs keep working with the same status codes; dedomil-style URLs are added beside them, as 301 redirects when they name the same page.
- Markup stays XHTML-compatible and in the existing style classes (`GMENU`, `NHRY`, `OPIS`, `MODELS`, `LOAD`, `info_NHIER`, `DATE`).
- Download counts are printed with a space as thousands separator and a trailing `x`: `1 519 378x`.
- The scraper sends `User-Agent: DedoMirror/1.0`, waits at least 1 second between requests by default, caches every fetched page on disk, and can resume.
- Every DB command is idempotent: running it twice leaves the same data.
- Tests follow the existing pattern: `check_*` functions in `tests/smoke_test.py`, registered in `run_checks()`, run with `MONGO_DB=dedo_test python -m tests.smoke_test` (expect `0` exit and no `FAIL` lines). Scraper parsers get their own `tests/scraper_test.py`, run with `python -m tests.scraper_test`.

## Review Focus

1. **A JAD that is not clean UTF-8 with CRLF** (LF-only line endings, a BOM, Latin-1 bytes, `MIDlet-Jar-URL` missing or in another case): the phone must still get a JAD whose `MIDlet-Jar-URL` is Dedo's jar URL. Test in Task 2: `check_jad_rewrite_variants`.
2. **A phone installing over the air requests the JAD and then the JAR**: that is one download, not two. Test in Task 2: `check_download_dedupe`.
3. **A fresh install with no download events**: `/games/top/month` must render an explanatory page with a link to All Time, not redirect to the home page as the current empty-listing code does. Test in Task 3: `check_top_month_empty`.
4. **Hostile or odd search text shown publicly in "Last found"** (`<script>`, regex characters, 2-character queries, queries that found nothing): it is escaped, only queries that found games appear, short ones are refused. Test in Task 5: `check_search_history_safety`.
5. **A file entry with no `filename`, or whose file is missing on disk**: the game page shows "unavailable" for it and its download URL is a 404 page, never a 500. Test in Task 2: `check_unavailable_files`.

---

### Task 1: Normalize the catalogue for downloads

Give each file entry an integer `id` taken from its dedomil `link`, and store `downloads` as an integer.

**Files:**
- Create: `dedo/migrations.py`
- Modify: `dedo/cli.py`, `compose.yaml` (the `indexes` service command), `README.md` (one paragraph under Running without Docker)
- Test: `tests/smoke_test.py`

**Interfaces:**
- Produces: `migrations.FILE_ID_PATTERN = re.compile(r'/download(?:-jar)?/(\d+)$')`; `migrations.migrate_catalogue(collection) -> dict` returning `{'games': int, 'files_with_id': int, 'downloads_converted': int}` (games changed in this run); CLI command `flask --app dedo.app migrate-catalogue`. After it runs: every file dict has `id: int` when its `link` matches (a JAD and its JAR share the id, as on dedomil), and every game has `downloads: int` (`None`, `''` or non-numeric becomes `0`).

- [ ] **Step 1: Write the failing test** `check_migrate_catalogue()`: seed one game with `downloads: "63867"` and files with links `http://dedomil.net/games/417/download/5520` (jad) and `…/download-jar/5520` (jar), and one game with `downloads: None` and a file without `link`. Assert after `migrate_catalogue(db.get_collection('games'))`: downloads are `63867` and `0` (type `int`); both files of game one have `id == 5520`; the link-less file has no `id`; a second run returns `{'games': 0, 'files_with_id': 0, 'downloads_converted': 0}`.
- [ ] **Step 2: Run** `MONGO_DB=dedo_test python -m tests.smoke_test` — expect FAIL on `migrate_catalogue` (ImportError).
- [ ] **Step 3: Implement `migrate_catalogue`** in Python over a cursor with `bulk_write` of `UpdateOne` per changed game (the resolution maps have dynamic keys, so no update pipeline). Add the click command in `cli.py` beside `create_indexes`, printing the counts. Change the compose `indexes` command to run `create-indexes` then `migrate-catalogue` (`sh -c "flask … create-indexes && flask … migrate-catalogue"`). `get_top_games` keeps its `$convert` so an unmigrated DB still sorts.
- [ ] **Step 4: Run the smoke test** — expect exit 0.
- [ ] **Step 5: Commit** `git commit -m "Add migrate-catalogue: integer downloads and file ids from dedomil links"`

### Task 2: Download endpoints, JAD rewriting and counting

**Files:**
- Create: `dedo/downloads.py` (JAD rewriting and client keys, no Flask routes)
- Modify: `dedo/blueprints/store.py`, `dedo/db.py`, `dedo/app.py` (robots lines), `dedo/templates/game.html`, `db.create_indexes` (events indexes)
- Test: `tests/smoke_test.py`

**Interfaces:**
- Consumes: file `id` and integer `downloads` from Task 1.
- Produces:
  - `downloads.rewrite_jad(data: bytes, jar_url: str, jar_size: int | None) -> bytes` — decode UTF-8 (strip BOM), falling back to Latin-1; keep the file's line ending (CRLF if any line has one, else LF); replace the value of the `MIDlet-Jar-URL` line (key matched case-insensitively) or append the line if absent; replace `MIDlet-Jar-Size` when `jar_size` is given; re-encode as UTF-8.
  - `downloads.client_key(remote_addr: str, user_agent: str, secret: str) -> str` — hex SHA-256 of `secret|addr|ua`. `secret` is `app.secret_key`-independent and comes from `db.get_download_salt()`: `DEDO_DOWNLOAD_SALT` from the environment, else a random salt stored once in the `settings` collection, so every gunicorn worker shares it (a per-process salt would count a JAD and its JAR twice when they reach different workers).
  - `db.get_file(game_id: int, file_id: int, jar: bool) -> tuple[dict, dict] | None` — `(game, file)`; with `jar=True` the file of type `jar`, else the first non-jar file (jad or `download`).
  - `db.record_download(game_id: int, file_id: int, client: str, window_minutes: int = 10) -> bool` — inserts `{game_id, file_id, client, at}` into `download_events` and `$inc`s the game's `downloads`, unless an event with the same `client` and `file_id` exists inside the window (returns `False`). `create_indexes` adds `download_events` indexes `[('client',1),('file_id',1),('at',-1)]` and TTL `at` with `expireAfterSeconds=35*86400`, and `[('at',-1),('game_id',1)]`.
  - Routes `store.download` `GET /games/<int:id>/download/<int:file_id>` and `store.download_jar` `GET /games/<int:id>/download-jar/<int:file_id>`. JAD responses are rewritten with `jar_url = canonical_url_for('store.download_jar', id=…, file_id=…)` and the jar's on-disk size; others are sent with `send_from_directory`. Both use `DOWNLOAD_TYPES` (add `.zip: application/zip`), `as_attachment=True`, `download_name=file['filename']`, and record the download only after the file is found. `HEAD` does not count.
  - `robots.txt` (indexing on) also disallows `{prefix}/games/*/download/` and `{prefix}/games/*/download-jar/`.

- [ ] **Step 1: Write failing tests**
  - `check_jad_rewrite_variants()` (pure): for inputs `b"MIDlet-Name: X\r\nMIDlet-Jar-URL: http://dedomil.net/a.jar\r\nMIDlet-Jar-Size: 1\r\n"`, the same with LF only, with a leading `\xef\xbb\xbf`, with `midlet-jar-url:` lowercase, with Latin-1 `MIDlet-Vendor: Caf\xe9`, and with no Jar-URL line, `rewrite_jad(data, "https://d.example/games/1/download-jar/7", 191233)` contains exactly one `MIDlet-Jar-URL: https://d.example/games/1/download-jar/7`, contains `MIDlet-Jar-Size: 191233`, never contains `dedomil.net`, keeps `\r\n` iff the input had it, and the Latin-1 case decodes to `Café` in UTF-8.
  - `check_download_endpoints(client)`: fixture game with `id 900000001`, file id `5520` for `smoke.jad`/`smoke.jar`. `GET /games/900000001/download/5520` → 200, `Content-Type` starts with `text/vnd.sun.j2me.app-descriptor`, `Content-Disposition` has `attachment` and `smoke.jad`, body has `MIDlet-Jar-URL: http://localhost/games/900000001/download-jar/5520`. `GET …/download-jar/5520` → 200 `application/java-archive`. Wrong game id for a valid file id → 404.
  - `check_download_dedupe(client)`: with `REMOTE_ADDR` and `User-Agent` fixed, JAD then JAR raises the game's `downloads` by 1; a different `REMOTE_ADDR` raises it by 1 more; a `HEAD` raises nothing.
  - `check_unavailable_files(client)`: a fixture file `{type: 'download', id: 777}` with no filename, and one whose filename is absent on disk. Game page contains `unavailable` twice and no `href="#"`; both download URLs → 404 HTML page (not 500); `downloads` unchanged.
- [ ] **Step 2: Run the smoke test** — expect these four to FAIL.
- [ ] **Step 3: Implement** `dedo/downloads.py`, the two `db` functions, the routes, and the template: each file with both `id` and a `filename` that exists on disk links to `url_for('store.download' or 'store.download_jar', …)`; a file with a filename but no `id` keeps its `/static/content/files/` link; anything else prints `unavailable` without a link. Compute file existence in `helpers.attach_file_sizes` (add `file['available']: bool`).
- [ ] **Step 4: Run the smoke test** — expect exit 0; also check the frozen API checks still pass.
- [ ] **Step 5: Commit** `git commit -m "Serve downloads through dedomil-style URLs with JAD rewriting and counting"`

### Task 3: Top 50 by month and all time

**Files:**
- Modify: `dedo/blueprints/store.py`, `dedo/db.py`, `dedo/helpers.py`, `dedo/app.py` (filter), `dedo/templates/macros.html`, `dedo/templates/list.html`
- Test: `tests/smoke_test.py`

**Interfaces:**
- Consumes: `download_events` from Task 2.
- Produces:
  - `helpers.spaced_int(value) -> str` — `1519378 → "1 519 378"`, `None`/non-numeric → `"0"`; template filter `spaced_int`.
  - `db.get_top_month(page: int, limit: int = 50, days: int = 30) -> list[dict]` and `db.count_top_month(limit: int = 50, days: int = 30) -> int` — aggregate events with `at >= now - days`, group by `game_id`, sort count desc then id asc, join game fields (no `resolutions`); each row has `period_downloads: int`. Both read one ranking, `db.top_month(limit, days)` (`@ttl_cache(300)`), which skips games missing from the catalogue before applying the cap, so the list and its count agree.
  - `macros.game_row(result, count=None)` — when `count` is given, prints `<span class="DATE">{{ count|spaced_int }}x</span>` instead of the date.
  - Routes: `store.top_games` (`/games/top[/page/N]`) stays all-time and now passes counts; new `store.top_month` `/games/top/month[/page/<int(signed=True):page>]`; new `store.top_all_legacy` `/games/top/all[/page/<int(signed=True):page>]` → 301 to `store.top_games` with the same page. Both top pages print `View as: Month | All Time` with the current one unlinked.
  - Empty month: `/games/top/month` renders 200 with `No downloads in the last 30 days yet.` and the All Time link.

- [ ] **Step 1: Write failing tests** `check_spaced_int()` (`0→"0"`, `999→"999"`, `1000→"1 000"`, `1519378→"1 519 378"`, `"63867"→"63 867"`, `None→"0"`), `check_top_month(client)` (insert events: 3 for game A, 1 for B, 5 older than 30 days for B; page lists A before B with `3x` and `1x`; `/games/top` lists `5x`-style all-time counts from `downloads`; `/games/top/all/page/2` → 301 to `/games/top/page/2`), and `check_top_month_empty(client)` (no events → 200 and the message).
- [ ] **Step 2: Run** — expect FAIL.
- [ ] **Step 3: Implement** the helpers, queries, routes and template changes. Add both top pages to the sitemap's fixed entries.
- [ ] **Step 4: Run** — expect exit 0.
- [ ] **Step 5: Commit** `git commit -m "Add a monthly Top 50 and show download counts in top lists"`

### Task 4: Vendor ranking, newest-first listings and Latest 15

**Files:**
- Modify: `dedo/db.py`, `dedo/blueprints/store.py`, `dedo/templates/vendors.html`, `dedo/templates/index.html`
- Test: `tests/smoke_test.py`

**Interfaces:**
- Consumes: `spaced_int` from Task 3; integer `downloads` from Task 1.
- Produces: `db.get_vendor_totals() -> list[dict]` (`{'vendor': str, 'downloads': int}`, sorted downloads desc then vendor asc, empty vendors dropped, `@ttl_cache(300)`). `db.get_vendors()` keeps its alphabetical contract for the sitemap and API. `db.get_games(..., sort='date')` sorts `date` desc, `id` desc (add `'date'` to `SORT_FIELDS`, and make the tie-break on `id` apply to every sort). `db.search(query, page=None, return_total=False, sort=None)` leaves results in their insertion order unless `sort` is given (`'date'` sorts date desc, id desc); the JSON API calls it without `sort`, and the HTML search results pass `sort='date'`.

- [ ] **Step 1: Write failing tests** `check_vendor_ranking(client)` (vendors page lists the fixture vendor with the larger download sum first and shows its total with `x`), `check_newest_first(client)` (a vendor page and a search result page list the 2021 fixture before the 2020 one), and extend the home-page check to require a link to `/games/latest` with text `Latest 15 Games`.
- [ ] **Step 2: Run** — expect FAIL.
- [ ] **Step 3: Implement**; the vendors view paginates `get_vendor_totals()` instead of `get_vendors()`. Uncomment the Latest 15 menu entry and order the menu as on dedomil: Search, Latest 15, Top 50, Vendors, Resolutions, then All games.
- [ ] **Step 4: Run** — expect exit 0; confirm the API vendor checks still pass unchanged.
- [ ] **Step 5: Commit** `git commit -m "Rank vendors by downloads and list vendor and search results newest first"`

### Task 5: Search parity

**Files:**
- Modify: `dedo/db.py`, `dedo/blueprints/store.py`, `dedo/templates/search.html`, `dedo/cli.py` (index)
- Test: `tests/smoke_test.py`

**Interfaces:**
- Produces: `SEARCH_MIN_LENGTH = 3`, `SEARCH_MAX_LENGTH = 25` in `store.py`; `db.log_search(query: str) -> None` (stores `{query, key: query.casefold().strip(), at}` in `searches`; called only when the search form is submitted and the query matches at least one game, never for a visit to a results URL, since crawlers follow the public "Last found" links, which carry `rel="nofollow"`); `db.get_last_found(limit: int = 20) -> list[str]` (latest distinct `key`s, newest first, returning the most recent original spelling); `db.count_searches_today() -> int` (documents with `at` since 00:00 UTC). `create_indexes` adds `searches` index `at` desc and TTL 7 days on `at`.
- Behaviour: a POST or GET query shorter than 3 characters after stripping goes back to the search form with `At least 3 characters!` and is not logged; longer than 25 is truncated to 25. The form page lists `Last found:` links (`url_for('store.search_query', query=q)`, or the `?q=` form when `q` contains `/`) joined by ` | `, then `Today search: N`.

- [ ] **Step 1: Write failing tests** `check_search_history(client)` (two successful searches and one with no match → form shows both successful ones, newest first, not the failed one; `Today search: 2`) and `check_search_history_safety(client)` (a query `<b>a.*` that matches a fixture title `<b>a.* game` appears escaped as `&lt;b&gt;a.*`; `ab` is refused with the message and not stored; paging to `/page/2` of an existing search does not add a row).
- [ ] **Step 2: Run** — expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — expect exit 0.
- [ ] **Step 5: Commit** `git commit -m "Add search history, today's search count and the 3-character minimum"`

### Task 6: Scrape dedomil's site structure

A standalone, resumable crawler that writes what only the live site knows. Run once; its output is committed.

**Files:**
- Create: `tools/scrape_dedomil.py`, `tests/scraper_test.py`, `tests/fixtures/dedomil/` (trimmed HTML of: `screens.html`, `category_1.html`, `category_6.html`, `category_listing.html`, `game_category.html`, `vendors.html` — save each with `curl -A DedoMirror/1.0`, cut down to the menu and body), `db/dedomil/site.json`, `db/dedomil/file_categories.json`
- Modify: `.gitignore` (the cache dir `tools/.scrape-cache/`)

**Interfaces:**
- Produces (parsers, all `(html: str) -> …`, no network):
  - `parse_resolution_links(html) -> dict[int, str]` — from `/games/screen/<id>/…` or `/games/category/<c>/screen/<id>/…` links with their `WxH` text.
  - `parse_category_page(html, category_id: int) -> dict` — `{'id', 'name', 'note', 'resolution_ids': list[int], 'lists_games': bool}`; `name` from `<title>` `Download <Name> Games …` (so `Nokia`), `note` the text of the `* …` notice or `None`, `lists_games` true when the page links games directly (N-Gage, Win Mobile).
  - `parse_listing(html) -> tuple[list[int], int]` — game ids in page order and the last page number (1 when there is no pager).
  - `parse_download_ids(html) -> set[int]` — ids from `/download/<n>` and `/download-jar/<n>` links.
  - `parse_vendor_page(html) -> list[tuple[int, str]]` — `(vendor_id, name)` from `/games/vendor/<id>/page/1` links.
- Produces (output files):
  - `db/dedomil/site.json`: `{"scraped_at": "<ISO date>", "resolutions": {"11": "320x240", …}, "vendors": {"1": "Gameloft", …}, "categories": [{"id": 1, "name": "Nokia", "note": "…", "resolutions": ["128x128", …], "lists_games": false}, …]}` (category 5 omitted when it 404s).
  - `db/dedomil/file_categories.json`: `{"<file_id>": [<category_id>, …], …}`, ids sorted.
- CLI: `python -I tools/scrape_dedomil.py --dump db/dump/dedomil/games.bson --out db/dedomil [--delay 1.0] [--cache tools/.scrape-cache] [--base http://dedomil.net]`.

Crawl order: `/games/screens` and every `/games/category/<1..13>`; `/games/vendors/page/1..last`; for each category and resolution id, every listing page; for categories with `lists_games`, `/games/category/<c>/page/N`. Each listing yields (game, category, resolution) triples. Assign files per triple without a request when the game's dump entry has exactly one model at that resolution (all its file ids get the category); otherwise fetch `/games/<g>/category/<c>/screen/<rid>` (or `/games/<g>/category/<c>` for `lists_games`) and give the category to the file ids that `parse_download_ids` returns. Retry a failed request 3 times with backoff, then log and continue; print a summary of skipped URLs at the end.

- [ ] **Step 1: Write failing tests** in `tests/scraper_test.py` (plain asserts, `main()` exits 1 on failure, same style as the smoke test): `parse_resolution_links(screens)[11] == "320x240"`; `parse_category_page(category_1, 1)` has `name == "Nokia"`, a note containing `X-Plore`, `11 in resolution_ids`, `lists_games is False`; `parse_category_page(category_6, 6)['lists_games'] is True`; `parse_listing(category_listing) == ([8096, 8099, 8107, 8121, 8166, 8169, 8213, 8216, 8224, 8304], 271)`; `parse_download_ids(game_category) == {93218}` (Jewel Fever, Nokia, 320x240); `(1, "Gameloft") in parse_vendor_page(vendors)`.
- [ ] **Step 2: Run** `python -m tests.scraper_test` — expect FAIL.
- [ ] **Step 3: Implement the parsers** with `html.parser.HTMLParser` subclasses, then the crawler.
- [ ] **Step 4: Run** `python -m tests.scraper_test` — expect exit 0.
- [ ] **Step 5: Run the crawl** (hours; in the background) and check: `site.json` has 12 categories and at least the 31 resolution ids listed in Findings; vendor count within 10 of the 1,509 distinct dump vendors; `file_categories.json` gives `49969` the category list `[2]`.
- [ ] **Step 6: Commit** `git commit -m "Add the dedomil structure scraper and its output"` (scraper, tests, fixtures, both JSON files).

### Task 7: Import dedomil's structure

**Files:**
- Modify: `dedo/migrations.py`, `dedo/cli.py`, `dedo/db.py` (indexes), `compose.yaml` (`indexes` command), `Dockerfile` (copy `db/dedomil/` into the image), `README.md`
- Test: `tests/smoke_test.py`

**Interfaces:**
- Consumes: Task 6 JSON files; file `id`s from Task 1.
- Produces: `migrations.import_dedomil(database, directory: str) -> dict` and CLI `flask --app dedo.app import-dedomil [DIRECTORY]` (default `db/dedomil`, a missing directory is a no-op with a message). It writes:
  - collection `categories`: `{id, name, note, resolutions: [str], lists_games: bool}` (replaced wholesale);
  - collections `resolution_ids` `{id: int, name: str}` and `vendor_ids` `{id: int, name: str}` (replaced wholesale);
  - on each file dict: `categories: list[int]` (from `file_categories.json`, `[]` when absent);
  - on each game: `categories: list[int]` (union over files) and `category_resolutions: list[str]` of `"<category_id>:<WxH>"`.
  - Indexes (in `create_indexes`): games `categories`, games `category_resolutions`, `resolution_ids.id` unique, `resolution_ids.name`, `vendor_ids.id` unique, `vendor_ids.name`.
  - Compose `indexes` runs `create-indexes && migrate-catalogue && import-dedomil`.

- [ ] **Step 1: Write the failing test** `check_import_dedomil()`: write a temp dir with a two-category `site.json` and a `file_categories.json` that tags fixture file `5520` with `[1, 2]`; after import the fixture game has `categories == [1, 2]` and `"1:240x320"` in `category_resolutions`, `categories` has 2 documents, and a second import changes nothing (compare documents).
- [ ] **Step 2: Run** — expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — expect exit 0. Then run all three commands against a full restore of the dump and check that game 417's 128x160 K500i files carry category `2`.
- [ ] **Step 5: Commit** `git commit -m "Import dedomil categories and numeric ids into MongoDB"`

### Task 8: Category pages

**Files:**
- Create: `dedo/templates/category.html` (resolution menu of one category)
- Modify: `dedo/db.py`, `dedo/blueprints/store.py`, `dedo/templates/index.html`, `dedo/templates/game.html`, `dedo/helpers.py` (`canonical_for_request`)
- Test: `tests/smoke_test.py`

**Interfaces:**
- Consumes: Task 7 collections and fields.
- Produces:
  - `db.get_categories() -> list[dict]` (sorted by `id`, `@ttl_cache(300)`), `db.get_category(id: int) -> dict | None`, `db.count_category_games(category_id: int, resolution: str | None = None) -> int`, `db.get_category_games(category_id: int, page: int, resolution: str | None = None) -> list[dict]` (newest first, via `categories` / `category_resolutions`).
  - Routes (all 404 for an unknown category): `store.category` `/games/category/<int:cid>` (the category's resolutions as `GMENU` links plus "All resolutions" and the note; when `lists_games`, the paged game list instead, with `/page/<int(signed=True):page>`); `store.category_all` `/games/category/<int:cid>/all[/page/N]`; `store.category_resolution` `/games/category/<int:cid>/screen/<resolution>[/page/N]`; `store.game_category` `/games/<int:id>/category/<int:cid>` and `/games/<int:id>/category/<int:cid>/screen/<resolution>`, which render `game.html` showing only files whose `categories` contains `cid` (404 when none match). Game links from category listings point at the filtered game page, as on dedomil.
  - Page titles follow dedomil: `<Name> Games`, `<Name> Games - <WxH>`.
  - Canonical of a filtered game page is the unfiltered game page; category listings are their own canonical and go in the sitemap; filtered game pages do not.
  - Home page lists every category as `<Name> Games` after Resolutions, in dedomil's order: Nokia, SonyEricsson, LG, Motorola, Samsung, BlackBerry, Alcatel, Amoi, ZTE, Panasonic, N-Gage, Win Mobile.

- [ ] **Step 1: Write failing tests** `check_category_pages(client)`: with two imported categories (Nokia `id 1` with resolution `240x320`; N-Gage `id 6` with `lists_games`) — `/games/category/1` lists `240x320` and the note; `/games/category/1/screen/240x320` lists the tagged fixture game linking to `/games/900000001/category/1/screen/240x320`; that page shows the category's model and not an untagged model at the same resolution, and its canonical is `/games/900000001/screen/240x320`; `/games/category/6` lists games; `/games/category/99` → 404; `/games/category/1/screen/999x999` → 404; home page links `/games/category/1` with `Nokia Games`; the sitemap contains `/games/category/1/screen/240x320`.
- [ ] **Step 2: Run** — expect FAIL.
- [ ] **Step 3: Implement**, reusing `helpers.paginate` and `list.html`.
- [ ] **Step 4: Run** — expect exit 0.
- [ ] **Step 5: Commit** `git commit -m "Add platform category pages and brand-filtered game pages"`

### Task 9: Dedomil URL compatibility

**Files:**
- Modify: `dedo/blueprints/store.py`, `dedo/db.py`
- Test: `tests/smoke_test.py`

**Interfaces:**
- Consumes: `resolution_ids` and `vendor_ids` from Task 7; routes from Tasks 3 and 8.
- Produces: `db.resolution_name(rid: int) -> str | None`, `db.vendor_name(vid: int) -> str | None` (both `@ttl_cache(300)`). 301 redirects, keeping `page` when greater than 1:
  - `/games/screen/<digits>[/page/N]` → `store.resolution_games` with the name;
  - `/games/<id>/screen/<digits>` → `store.game_resolution`;
  - `/games/category/<cid>/screen/<digits>[/page/N]` → `store.category_resolution`;
  - `/games/<id>/category/<cid>/screen/<digits>` → `store.game_category`;
  - `/games/vendor/<digits>[/page/N]` → the vendor's page (path or query form by the slash rule) when no vendor is literally named `<digits>` (none is today) and the id is known;
  - `/games/vendors/page/N`, `/games/latest`, `/games/search/<q>/page/N`, `/games/<id>/screens` already match.
  An unknown numeric id is a 404. Implement inside the existing views: a resolution that is all digits is looked up before the normal 404 path; this needs no new URL rules, since `<resolution>` and `<vendor>` already capture digits.

- [ ] **Step 1: Write failing tests** `check_dedomil_urls(client)`: with `resolution_ids` `{11: '240x320'}` and `vendor_ids` `{1: 'Smoke Vendor'}` seeded — `/games/screen/11/page/2` → 301 `/games/screen/240x320/page/2`; `/games/screen/11/page/1` → 301 `/games/screen/240x320`; `/games/900000001/screen/11` → 301 `/games/900000001/screen/240x320`; `/games/category/1/screen/11/page/1` → 301 `/games/category/1/screen/240x320`; `/games/vendor/1/page/1` → 301 `/games/vendor/Smoke%20Vendor`; `/games/screen/12345` → 404; `/games/vendor/12345` → 404.
- [ ] **Step 2: Run** — expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the smoke test and the scraper test — expect exit 0 for both.
- [ ] **Step 5: Commit** `git commit -m "Redirect dedomil's numeric resolution and vendor URLs"`

---

## Verification after the last task

- `MONGO_DB=dedo_test python -m tests.smoke_test` and `python -m tests.scraper_test` exit 0.
- `docker compose up -d --build --wait` on a fresh volume restores the dump, and `docker compose logs indexes` shows all three commands succeeding.
- On that stack: install a JAD from a game page with a J2ME emulator (or check with `curl`) and see `MIDlet-Jar-URL` pointing at the stack; the game's download count rises by one; the game appears on `/games/top/month`.
- Spot-check five dedomil URLs from the Findings table against the stack and compare the pages side by side.
