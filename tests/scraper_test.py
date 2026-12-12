#!/usr/bin/env python3
"""Check the dedomil scraper's HTML parsers against saved pages.

The pages under tests/fixtures/dedomil/ were fetched from dedomil.net with
the scraper's User-Agent and trimmed to the menu and body.  The parsers are
pure functions, so this test needs no network or MongoDB:

    python -m tests.scraper_test

Run it from the repo root.  Exit status is 0 when every check passes and 1
otherwise.
"""

import sys
from pathlib import Path

from tools.scrape_dedomil import (
    parse_category_page,
    parse_download_ids,
    parse_listing,
    parse_resolution_links,
    parse_vendor_name,
    parse_vendor_page,
)

FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'dedomil'


def fixture(name):
    return (FIXTURES / name).read_text(encoding='utf-8')


def check_resolution_links():
    resolutions = parse_resolution_links(fixture('screens.html'))
    assert resolutions.get(11) == '320x240', resolutions


def check_nokia_category():
    category = parse_category_page(fixture('category_1.html'), 1)
    assert category['id'] == 1, category
    assert category['name'] == 'Nokia', category
    assert category['note'] and 'X-Plore' in category['note'], category
    assert 11 in category['resolution_ids'], category
    assert category['lists_games'] is False, category


def check_ngage_category():
    category = parse_category_page(fixture('category_6.html'), 6)
    assert category['name'] == 'N-Gage', category
    assert category['lists_games'] is True, category


def check_listing():
    games, last_page = parse_listing(fixture('category_listing.html'))
    assert games == [8096, 8099, 8107, 8121, 8166, 8169, 8213, 8216, 8224, 8304], games
    assert last_page == 271, last_page


def check_download_ids():
    ids = parse_download_ids(fixture('game_category.html'))
    assert ids == {93218}, ids


def check_vendors():
    vendors = parse_vendor_page(fixture('vendors.html'))
    assert (1, 'Gameloft') in vendors, vendors
    assert len({vendor_id for vendor_id, _ in vendors}) == len(vendors), vendors


def check_vendor_name():
    assert parse_vendor_name(fixture('vendor_page.html')) == 'Gameloft'
    # A vendor whose own name ends in "Games" keeps that word.
    assert parse_vendor_name(
        '<title>Download SBC Games Games Java Game - dedomil.net</title>'
    ) == 'SBC Games'


def main():
    checks = [
        ('resolution links', check_resolution_links),
        ('Nokia category', check_nokia_category),
        ('N-Gage category', check_ngage_category),
        ('listing', check_listing),
        ('download ids', check_download_ids),
        ('vendors', check_vendors),
        ('vendor name', check_vendor_name),
    ]
    failures = 0
    for name, check in checks:
        try:
            check()
        except AssertionError as error:
            failures += 1
            print(f'FAIL {name}: {error}')
        else:
            print(f'ok   {name}')
    print(f'\n{len(checks) - failures}/{len(checks)} checks passed')
    sys.exit(0 if failures == 0 else 1)


if __name__ == '__main__':
    main()
