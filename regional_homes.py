"""Regional home search and transactional imports for the portable Buggy Maps launcher."""

import argparse
from collections import Counter
from contextlib import closing
import csv
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import sys
import unicodedata
from urllib.parse import parse_qs, urlsplit


COUNTIES = {
    'ny-metro': ('Bronx', 'Kings', 'New York', 'Queens', 'Richmond', 'Nassau', 'Suffolk', 'Westchester', 'Rockland'),
    'broward': ('Broward',),
}
STATES = {'ny-metro': 'NY', 'broward': 'FL'}
TYPES = {'single_family', 'townhouse', 'condo', 'coop', 'multifamily', 'residential'}
LINKS = {
    'ny-metro': [{'label': 'OneKey MLS', 'url': 'https://www.onekeymls.com/'},
                 {'label': 'Citysnap', 'url': 'https://www.citysnap.com/'}],
    'broward': [{'label': 'South Florida MLS', 'url': 'https://www.sfpropertysearch.com/en'}],
}
PROVIDERS = {'rebny': 'ny-metro', 'onekey': 'ny-metro', 'miami-rworld': 'broward'}
STREET_ALIASES = {'street': 'st', 'avenue': 'ave', 'road': 'rd', 'drive': 'dr', 'boulevard': 'blvd',
                  'court': 'ct', 'lane': 'ln', 'place': 'pl', 'terrace': 'ter', 'circle': 'cir',
                  'north': 'n', 'south': 's', 'east': 'e', 'west': 'w', 'northeast': 'ne',
                  'northwest': 'nw', 'southeast': 'se', 'southwest': 'sw'}
UNIT_WORDS = {'apt', 'apartment', 'unit', 'suite'}
HOME_ID = re.compile(r'(?:[A-Za-z0-9:_.-]|%[0-9A-Fa-f]{2})+')
HOUSE_NUMBER = re.compile(r'^\s*(\d+[A-Za-z]?(?:[-/]\d+[A-Za-z]?)?)\s+(?=\S)')
SCHEMA = """
CREATE TABLE IF NOT EXISTS home (
    id TEXT PRIMARY KEY, region TEXT NOT NULL, county TEXT NOT NULL,
    property_type TEXT NOT NULL, longitude REAL, latitude REAL, match_key TEXT, parcel_key TEXT, record TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS home_region_type ON home(region, property_type, id);
CREATE INDEX IF NOT EXISTS home_region_county ON home(region, county);
CREATE INDEX IF NOT EXISTS home_region_location ON home(region, longitude, latitude);
CREATE INDEX IF NOT EXISTS home_region_match ON home(region, match_key);
CREATE INDEX IF NOT EXISTS home_region_parcel ON home(region, county, parcel_key);
CREATE VIRTUAL TABLE IF NOT EXISTS home_search USING fts5(terms);
CREATE TABLE IF NOT EXISTS coverage (
    region TEXT NOT NULL, county TEXT NOT NULL, records INTEGER NOT NULL, mapped INTEGER NOT NULL,
    source_date TEXT, source_year INTEGER, PRIMARY KEY (region, county)
);
CREATE TABLE IF NOT EXISTS listing_feed (
    provider TEXT PRIMARY KEY, region TEXT NOT NULL, checked_at TEXT NOT NULL, valid_until TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS listing (
    region TEXT NOT NULL, provider TEXT NOT NULL, match_key TEXT, parcel_key TEXT, id TEXT NOT NULL, county TEXT NOT NULL,
    property_type TEXT NOT NULL, longitude REAL, latitude REAL, terms TEXT NOT NULL, home_id TEXT, record TEXT NOT NULL,
    PRIMARY KEY (provider, id)
);
CREATE INDEX IF NOT EXISTS listing_region_home ON listing(region, home_id);
"""


def default_db():
    data_dir = Path(os.environ.get('LOCALAPPDATA') or Path.home() / '.local' / 'share')
    return data_dir / 'BuggyMaps' / 'regional-homes.sqlite3'


def normalize(value):
    value = unicodedata.normalize('NFKD', str(value or '').casefold())
    value = ''.join(character for character in value if not unicodedata.combining(character))
    return ' '.join(re.findall(r'[a-z0-9]+', value))


def search_terms(value):
    return [STREET_ALIASES.get(word, word) for word in normalize(value).split() if word not in UNIT_WORDS]


def match_key(row):
    street = ' '.join(search_terms(row['address']))
    raw_number = re.match(r'^\d+[A-Za-z]?(?:[-/]\d+[A-Za-z]?)?(?=\s)', row['address'])
    if not raw_number or not re.fullmatch(r'\d{5}', row.get('zip') or '') or not street:
        return None
    if (row.get('recordLevel') == 'building' or row.get('propertyType') in {'condo', 'coop'}) and not row.get('unit'):
        return None
    # Preserve the actual number format for Queens and other compound house numbers.
    unit = re.sub(r'^\s*(?:#\s*|(?:apt|unit)\s+)', '', row.get('unit') or '', flags=re.I)
    return '|'.join([raw_number[0].lower(), street, row['zip'], normalize(unit)])


def parcel_key(row):
    parcel = normalize(row.get('parcelId'))
    unit = normalize(re.sub(r'^\s*(?:#\s*|(?:apt|unit)\s+)', '', row.get('unit') or '', flags=re.I))
    if not parcel or not unit and (row.get('recordLevel') == 'building' or row['propertyType'] in {'condo', 'coop'}):
        return None
    return parcel + '|' + unit


def public_url(value):
    if not isinstance(value, str):
        return False
    try:
        parsed = urlsplit(value)
        return (parsed.scheme == 'https' and bool(parsed.hostname) and not parsed.username and
                not parsed.password and not {key.lower() for key in parse_qs(parsed.query)}.intersection(
                    {'token', 'access_token', 'server_token', 'key', 'apikey', 'api_key'}))
    except ValueError:
        return False


def valid_date(value):
    if not isinstance(value, str) or not re.match(r'^\d{4}-\d\d-\d\d(?:$|T)', value):
        return False
    try:
        datetime.fromisoformat(value.replace('Z', '+00:00'))
        return True
    except ValueError:
        return False


def timestamp(value):
    if not valid_date(value) or 'T' not in value:
        raise ValueError('Expected a timestamp with timezone')
    date = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if date.tzinfo is None:
        raise ValueError('Expected a timestamp with timezone')
    return date.astimezone(timezone.utc).isoformat(timespec='seconds')


def positive(value):
    return type(value) in (float, int) and math.isfinite(value) and value > 0


def clean_home(row):
    region = row.get('region')
    if region not in COUNTIES or row.get('county') not in COUNTIES[region] or row.get('state') != STATES[region]:
        raise ValueError('Home is outside the supported jurisdictions')
    if not isinstance(row.get('id'), str) or len(row['id']) > 180 or not HOME_ID.fullmatch(row['id']):
        raise ValueError('Invalid source home ID')
    if not isinstance(row.get('address'), str) or not row['address'].strip() or not public_url(row.get('sourceUrl')):
        raise ValueError('Home needs a public source and address')
    if row.get('propertyType') not in TYPES or row.get('recordLevel') not in {'parcel', 'building', 'unit'}:
        raise ValueError('Unsupported property classification')
    fields = ('id', 'region', 'county', 'address', 'state', 'propertyType', 'recordLevel', 'sourceUrl')
    clean = {field: row[field] for field in fields}
    for field in ('city', 'unit', 'parcelId'):
        if isinstance(row.get(field), str) and row[field].strip():
            clean[field] = row[field].strip()
    if isinstance(row.get('zip'), str) and re.fullmatch(r'\d{5}', row['zip']):
        clean['zip'] = row['zip']
    for field in ('sourceDate', 'lastSaleDate'):
        if valid_date(row.get(field)):
            clean[field] = row[field]
    if isinstance(row.get('lastSaleMonth'), str) and re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', row['lastSaleMonth']):
        clean['lastSaleMonth'] = row['lastSaleMonth']
    if type(row.get('sourceYear')) is int and 1900 <= row['sourceYear'] <= datetime.now().year:
        clean['sourceYear'] = row['sourceYear']
    for field in ('locationSourceUrl', 'lastSaleSourceUrl'):
        if public_url(row.get(field)):
            clean[field] = row[field]
    if positive(row.get('assessedValueUsd')):
        clean['assessedValueUsd'] = row['assessedValueUsd']
    if positive(row.get('lastSalePriceUsd')) and ('lastSaleDate' in clean or 'lastSaleMonth' in clean):
        clean['lastSalePriceUsd'] = row['lastSalePriceUsd']
    latitude, longitude = row.get('latitude'), row.get('longitude')
    extent = {'ny-metro': (-74.4, 40.4, -71.7, 41.4), 'broward': (-81, 25.9, -79.9, 26.5)}[region]
    if (type(latitude) in (int, float) and type(longitude) in (int, float) and
            extent[0] <= longitude <= extent[2] and extent[1] <= latitude <= extent[3]):
        clean.update(latitude=latitude, longitude=longitude)
    return clean


def home_terms(home):
    return ' '.join(search_terms(' '.join(home.get(key, '') for key in ('address', 'unit', 'city', 'zip', 'county'))))


def relink_listings(connection, region, county=None):
    connection.execute('''UPDATE listing AS l SET home_id = CASE WHEN l.parcel_key IS NOT NULL THEN (
        SELECT min(h.id) FROM home h WHERE h.region=l.region AND h.county=l.county AND h.parcel_key=l.parcel_key
        HAVING count(*)=1
    ) ELSE (
        SELECT min(h.id) FROM home h WHERE h.region=l.region AND h.county=l.county AND h.match_key=l.match_key
        HAVING count(*)=1
    ) END WHERE l.region=? AND (? IS NULL OR l.county=?)''', (region, county, county))


def import_homes(connection, stream, region, county):
    if county not in COUNTIES[region]:
        raise ValueError('County does not belong to selected region')
    with connection:
        connection.execute('DELETE FROM home_search WHERE rowid IN (SELECT rowid FROM home WHERE region=? AND county=?)', (region, county))
        connection.execute('DELETE FROM home WHERE region=? AND county=?', (region, county))
        records = mapped = 0
        dates, years = Counter(), Counter()
        for line in stream:
            if not line.strip():
                continue
            home = clean_home(json.loads(line))
            if region != home['region'] or county != home['county']:
                raise ValueError('Snapshot mixes counties')
            row = connection.execute('INSERT INTO home VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)', (
                home['id'], region, county, home['propertyType'], home.get('longitude'), home.get('latitude'),
                match_key(home), parcel_key(home), json.dumps(home, separators=(',', ':'))))
            connection.execute('INSERT INTO home_search (rowid, terms) VALUES (?, ?)', (row.lastrowid, home_terms(home)))
            records += 1
            mapped += 'latitude' in home
            if home.get('sourceDate'):
                dates[home['sourceDate']] += 1
            if home.get('sourceYear'):
                years[home['sourceYear']] += 1
        if not records:
            raise ValueError('Empty snapshot. Previous county data retained.')
        source_date = dates.most_common(1)[0][0] if dates else None
        source_year = years.most_common(1)[0][0] if years else None
        connection.execute('INSERT OR REPLACE INTO coverage VALUES (?, ?, ?, ?, ?, ?)', (region, county, records, mapped, source_date, source_year))
        relink_listings(connection, region, county)
    return {'county': county, 'records': records, 'mapped': mapped, 'sourceDate': source_date, 'sourceYear': source_year}


def put_listings(connection, stream, provider, checked_at, valid_until):
    region = PROVIDERS[provider]
    checked, expires = timestamp(checked_at), timestamp(valid_until)
    now = datetime.now(timezone.utc)
    if not datetime.fromisoformat(checked) <= now < datetime.fromisoformat(expires) <= datetime.fromisoformat(checked) + timedelta(days=1):
        raise ValueError('Listing snapshot must be current and expire within 24 hours of the feed check')
    count = 0
    with connection:
        connection.execute('BEGIN IMMEDIATE')
        existing = connection.execute('SELECT checked_at FROM listing_feed WHERE provider=?', (provider,)).fetchone()
        if existing and existing[0] > checked:
            raise ValueError('A newer feed snapshot is already loaded')
        connection.execute('DELETE FROM listing WHERE provider=?', (provider,))
        for line in stream:
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict) or row.get('transactionType') not in {'sale', 'lease'}:
                raise ValueError('Each approved listing must identify its transaction type as sale or lease')
            # Inputs are approved IDX exports normalized by the operator, explicitly permitting both address and listing display.
            if (row['transactionType'] != 'sale' or row.get('region') != region or row.get('state') != STATES[region] or
                    row.get('county') not in COUNTIES[region] or
                    row.get('internetListingDisplay') is not True or row.get('internetAddressDisplay') is not True or
                    row.get('propertyType') not in TYPES or row.get('status') != 'Active' or not positive(row.get('askingPriceUsd'))):
                continue
            if (not public_url(row.get('sourceUrl')) or not isinstance(row.get('id'), str) or
                    not re.fullmatch(r'[A-Za-z0-9:_.-]{1,120}', row['id']) or
                    not isinstance(row.get('address'), str) or (row.get('unit') is not None and not isinstance(row['unit'], str))):
                continue
            try:
                updated = timestamp(row.get('sourceUpdatedAt'))
                home = clean_home({**row, 'id': 'mls:' + provider + ':' + row['id'],
                                   'recordLevel': 'unit' if row.get('unit') else 'parcel'})
            except ValueError:
                continue
            if updated > checked:
                continue
            facts = {field: row[field] for field in ('askingPriceUsd', 'sourceUrl', 'status')}
            facts.update(sourceUpdatedAt=updated, checkedAt=checked)
            listing_home = {key: value for key, value in home.items()
                            if key not in {'sourceDate', 'sourceYear', 'assessedValueUsd', 'lastSalePriceUsd', 'lastSaleDate',
                                           'lastSaleMonth', 'lastSaleSourceUrl'}}
            listing_home['listing'] = facts
            listing_home['listingOnly'] = True
            connection.execute('INSERT INTO listing VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)', (
                region, provider, match_key(home), parcel_key(home), home['id'], home['county'], home['propertyType'],
                home.get('longitude'), home.get('latitude'), home_terms(home), json.dumps(listing_home)))
            count += 1
        connection.execute('INSERT OR REPLACE INTO listing_feed VALUES (?, ?, ?, ?)', (provider, region, checked, expires))
        relink_listings(connection, region)
    return count


def parse_search(values):
    def get(key, default=''):
        return values.get(key, [default])[0]

    region, mode, property_type = get('region'), get('mode', 'all'), get('propertyType')
    if region not in COUNTIES or mode not in {'all', 'for-sale'} or property_type and property_type not in TYPES:
        raise ValueError('Invalid region, display mode or property type')
    q, cursor = get('q'), get('cursor')
    if len(q) > 160 or cursor and (len(cursor) > 180 or not HOME_ID.fullmatch(cursor)):
        raise ValueError('Invalid search text or cursor')
    limit = int(get('limit', '25'))
    if not 1 <= limit <= 50:
        raise ValueError('Limit must be between 1 and 50')
    bbox = tuple(float(value) for value in get('bbox').split(',')) if get('bbox') else ()
    if bbox and (len(bbox) != 4 or not (-180 <= bbox[0] < bbox[2] <= 180 and -90 <= bbox[1] < bbox[3] <= 90)):
        raise ValueError('Invalid map bounds')
    terms = search_terms(q)
    number = HOUSE_NUMBER.match(q)
    exact_count = 0
    if len(terms) > 1 and number:
        address_number = number[1]
        if not re.fullmatch(r'\d{5}', address_number) or set(terms[1:]).intersection(STREET_ALIASES.values()):
            exact_count = len(search_terms(address_number))
    return region, mode, property_type, terms, exact_count, cursor, limit, bbox


def search(db_path, parameters):
    region, mode, property_type, terms, exact_count, cursor, limit, bbox = parse_search(parameters)
    result = {'homes': [], 'nextCursor': None, 'coverage': [], 'listingStatus': 'unavailable', 'listingLinks': LINKS[region]}
    if not db_path.is_file():
        return result
    with closing(sqlite3.connect(db_path.resolve().as_uri() + '?mode=ro', uri=True, timeout=3)) as connection:
        connection.execute('BEGIN')
        now = datetime.now(timezone.utc).isoformat(timespec='seconds')
        coverage = connection.execute('SELECT county, records, mapped, source_date, source_year FROM coverage WHERE region=? ORDER BY county', (region,))
        result['coverage'] = [dict(county=county, records=records, mapped=mapped, sourceDate=date, sourceYear=year)
                              for county, records, mapped, date, year in coverage]
        listing_available = connection.execute('SELECT 1 FROM listing_feed WHERE region=? AND valid_until>? LIMIT 1', (region, now)).fetchone()
        if listing_available:
            result['listingStatus'] = 'available'
        elif mode == 'for-sale':
            return result
        conditions = ['h.region=?', 'h.id>?']
        arguments = [region, cursor]
        if property_type:
            conditions.append('h.property_type=?')
            arguments.append(property_type)
        if bbox:
            longitude = "coalesce(h.longitude, json_extract(current_listing, '$.longitude'))" if listing_available else 'h.longitude'
            latitude = "coalesce(h.latitude, json_extract(current_listing, '$.latitude'))" if listing_available else 'h.latitude'
            conditions.extend([longitude + ' BETWEEN ? AND ?', latitude + ' BETWEEN ? AND ?'])
            arguments.extend([bbox[0], bbox[2], bbox[1], bbox[3]])
        if terms:
            conditions.append('h.rowid IN (SELECT rowid FROM home_search WHERE home_search MATCH ?)')
            arguments.append(' AND '.join('"' + value + '"' + ('*' if index >= exact_count else '')
                                          for index, value in enumerate(terms)))
        listing = 'NULL'
        standalone = ''
        listing_arguments = []
        if listing_available:
            listing = '''(SELECT CASE WHEN count(*)=1 THEN min(l.record) END FROM listing l
                JOIN listing_feed f ON f.provider=l.provider AND f.valid_until>?
                WHERE l.region=h.region AND l.home_id=h.id)'''
            arguments.insert(0, now)
            listing_conditions = ['l.region=?', 'l.id>?', 'f.valid_until>?', '''(l.home_id IS NULL OR 1<>(
                SELECT count(*) FROM listing duplicate JOIN listing_feed live USING(provider)
                WHERE duplicate.region=l.region AND duplicate.home_id=l.home_id AND live.valid_until>?
            ))''']
            listing_arguments = [region, cursor, now, now]
            if property_type:
                listing_conditions.append('l.property_type=?')
                listing_arguments.append(property_type)
            if bbox:
                listing_conditions.extend(['l.longitude BETWEEN ? AND ?', 'l.latitude BETWEEN ? AND ?'])
                listing_arguments.extend([bbox[0], bbox[2], bbox[1], bbox[3]])
            for index, term in enumerate(terms):
                listing_conditions.append("(' ' || l.terms || ' ') LIKE ?")
                listing_arguments.append('% ' + term + (' ' if index < exact_count else '') + '%')
            standalone = (' UNION ALL SELECT l.id, l.record, NULL FROM listing l JOIN listing_feed f USING(provider) WHERE '
                          + ' AND '.join(listing_conditions))
        if mode == 'for-sale':
            conditions.append('h.id IN (SELECT active.home_id FROM listing active JOIN listing_feed live USING(provider) WHERE active.region=? AND live.valid_until>?)')
            arguments.extend([region, now])
            conditions.append('current_listing IS NOT NULL')
        rows = connection.execute(f'SELECT h.id, h.record, {listing} AS current_listing FROM home h WHERE '
                                  + ' AND '.join(conditions) + standalone + ' ORDER BY 1 LIMIT ?',
                                  (*arguments, *listing_arguments, limit + 1)).fetchall()
        for _, record, current_listing in rows[:limit]:
            home = json.loads(record)
            if current_listing:
                listed_home = json.loads(current_listing)
                home['listing'] = listed_home['listing']
                if 'latitude' not in home and 'latitude' in listed_home:
                    home.update(latitude=listed_home['latitude'], longitude=listed_home['longitude'],
                                locationSourceUrl=listed_home['sourceUrl'])
            result['homes'].append(home)
        if len(rows) > limit:
            result['nextCursor'] = rows[limit - 1][0]
    return result


def export_supabase(connection, stream, region):
    """Write a transactional psql script for only the covered counties and current regional feeds."""
    connection.execute('BEGIN')
    writer = csv.writer(stream, lineterminator='\n')
    counties = connection.execute('SELECT * FROM coverage WHERE region=? ORDER BY county', (region,)).fetchall()
    if not counties:
        raise ValueError('Import at least one county before exporting')
    print('\\set ON_ERROR_STOP on\nBEGIN;', file=stream)
    print(f"SELECT pg_advisory_xact_lock(hashtext('buggy-regional-homes:{region}'));", file=stream)
    for _, county, *_ in counties:
        print(f"DELETE FROM regional_homes.home WHERE region='{region}' AND county='{county}';", file=stream)
        print(f"DELETE FROM regional_homes.coverage WHERE region='{region}' AND county='{county}';", file=stream)
    print('\\copy regional_homes.home (id, region, county, property_type, longitude, latitude, match_key, parcel_key, record, terms) FROM STDIN CSV', file=stream)
    writer.writerows(connection.execute('SELECT h.*, s.terms FROM home h JOIN home_search s ON h.rowid=s.rowid WHERE h.region=?', (region,)))
    print('\\.\n\\copy regional_homes.coverage FROM STDIN CSV', file=stream)
    writer.writerows(counties)
    print('\\.', file=stream)
    now = datetime.now(timezone.utc).isoformat(timespec='seconds')
    feeds = connection.execute('SELECT * FROM listing_feed WHERE region=?', (region,)).fetchall()
    for provider, _, checked, _ in feeds:
        if PROVIDERS.get(provider) != region:
            raise ValueError('Unknown provider in listing index')
        checked = timestamp(checked)
        print(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM regional_homes.listing_feed WHERE provider='{provider}' "
              f"AND checked_at>'{checked}'::timestamptz) THEN RAISE EXCEPTION 'A newer listing snapshot is loaded'; "
              'END IF; END $$;', file=stream)
        print(f"DELETE FROM regional_homes.listing WHERE provider='{provider}';", file=stream)
        print(f"DELETE FROM regional_homes.listing_feed WHERE provider='{provider}';", file=stream)
    if feeds:
        print('\\copy regional_homes.listing_feed FROM STDIN CSV', file=stream)
        writer.writerows(feeds)
        print('\\.\n\\copy regional_homes.listing (region, provider, match_key, parcel_key, id, county, property_type, longitude, latitude, terms, home_id, record) FROM STDIN CSV', file=stream)
        writer.writerows(connection.execute('SELECT l.* FROM listing l JOIN listing_feed f USING(provider) WHERE l.region=? AND f.valid_until>?', (region, now)))
        print('\\.', file=stream)
    print('COMMIT;', file=stream)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, default=default_db())
    commands = parser.add_subparsers(dest='command', required=True)
    homes = commands.add_parser('import-homes')
    homes.add_argument('region', choices=COUNTIES)
    homes.add_argument('county')
    homes.add_argument('input', type=Path)
    listings = commands.add_parser('import-listings')
    listings.add_argument('provider', choices=PROVIDERS)
    listings.add_argument('input', type=Path)
    listings.add_argument('--checked-at', required=True)
    listings.add_argument('--valid-until', required=True)
    listings.add_argument('--idx-display-approved', required=True, action='store_true')
    export = commands.add_parser('export-supabase')
    export.add_argument('region', choices=COUNTIES)
    export.add_argument('output', type=Path)
    args = parser.parse_args()
    args.db.parent.mkdir(parents=True, exist_ok=True)
    try:
        if args.command == 'export-supabase':
            if not args.db.is_file():
                raise ValueError('Import public records before exporting')
            with closing(sqlite3.connect(args.db)) as db, args.output.open('w', encoding='utf-8', newline='') as stream:
                export_supabase(db, stream, args.region)
            return 0
        with closing(sqlite3.connect(args.db)) as db, args.input.open(encoding='utf-8-sig') as stream:
            db.executescript(SCHEMA)
            db.execute('PRAGMA journal_mode=WAL')
            if args.command == 'import-homes':
                result = import_homes(db, stream, args.region, args.county)
            else:
                result = {'provider': args.provider, 'listings': put_listings(db, stream, args.provider, args.checked_at, args.valid_until)}
        print(json.dumps(result))
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f'Import failed: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
