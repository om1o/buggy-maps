"""Pack the public regional homes index into gzip members for range-based hosting."""

import argparse
import base64
from contextlib import closing
import gzip
import json
from pathlib import Path
import sqlite3
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from regional_homes import COUNTIES, default_db  # noqa: E402


TYPE_MASKS = {name: 1 << i for i, name in enumerate(
    ('single_family', 'townhouse', 'condo', 'coop', 'multifamily', 'residential'))}
CHUNK_ROWS = 1536
BUNDLE_BYTES = 4 * 1024 * 1024
BLOOM_BYTES = 4096
FNV_OFFSET = 2166136261
FNV_PRIME = 16777619


def add_hash(bits, hashed):
    step = (hashed >> 16) | 1
    for i in range(4):
        bit = (hashed + i * step) & 32767
        bits[bit >> 3] |= 1 << (bit & 7)


def bloom_for(tokens):
    bits = bytearray(BLOOM_BYTES)
    prefix_start = ((FNV_OFFSET ^ ord('^')) * FNV_PRIME) & 0xffffffff
    exact_start = ((FNV_OFFSET ^ ord('=')) * FNV_PRIME) & 0xffffffff
    for token in tokens:
        prefix_hash = prefix_start
        exact_hash = exact_start
        for character in token:
            value = ord(character)
            prefix_hash = ((prefix_hash ^ value) * FNV_PRIME) & 0xffffffff
            exact_hash = ((exact_hash ^ value) * FNV_PRIME) & 0xffffffff
            add_hash(bits, prefix_hash)
        add_hash(bits, exact_hash)
    return base64.b64encode(bits).decode('ascii')


def public_rows(db, region):
    # Sort only row IDs and their keys. Large record strings are looked up after sorting.
    ordered = db.execute('''
        SELECT rowid FROM home WHERE region = ?
        ORDER BY latitude IS NULL, CAST(latitude * 20 AS INTEGER),
            CAST(longitude * 20 AS INTEGER), json_extract(record, '$.zip'), id
    ''', (region,))
    for row_id, in ordered:
        yield db.execute('''
            SELECT s.terms, h.record, h.longitude, h.latitude, h.property_type
            FROM home h JOIN home_search s ON s.rowid = h.rowid WHERE h.rowid = ?
        ''', (row_id,)).fetchone()


def make_member(rows):
    tokens = set()
    serialized = []
    bounds = None
    types = 0
    for terms, record, x, y, property_type in rows:
        tokens.update(terms.split())
        serialized.append(f'[{json.dumps(terms, ensure_ascii=True)},{record}]')
        if x is not None and y is not None:
            bounds = [x, y, x, y] if bounds is None else [
                min(bounds[0], x), min(bounds[1], y), max(bounds[2], x), max(bounds[3], y)]
        types |= TYPE_MASKS[property_type]
    data = gzip.compress(('[' + ','.join(serialized) + ']').encode(), compresslevel=5, mtime=0)
    return data, {'count': len(rows), 'bounds': bounds, 'types': types, 'bloom': bloom_for(tokens)}


def row_chunks(rows):
    chunk = []
    for row in rows:
        if chunk and (len(chunk) == CHUNK_ROWS or (row[3] is None) != (chunk[-1][3] is None)):
            yield chunk
            chunk = []
        chunk.append(row)
    if chunk:
        yield chunk


def write_region(db, region, output):
    coverage = [dict(county=county, records=records, mapped=mapped, sourceDate=date, sourceYear=year)
                for county, records, mapped, date, year in db.execute('''
                    SELECT county, records, mapped, source_date, source_year
                    FROM coverage WHERE region = ? ORDER BY county
                ''', (region,))]
    if {row['county'] for row in coverage} != set(COUNTIES[region]):
        raise ValueError(f'{region}: the source database is missing county coverage')
    count = sum(row['records'] for row in coverage)
    if not count:
        raise ValueError(f'{region}: the source database has no records')

    destination = output / region
    destination.mkdir(parents=True, exist_ok=False)
    manifest = {'version': 1, 'coverage': coverage, 'count': count, 'chunks': []}
    bundle = bytearray()
    bundle_number = 0
    row_count = 0
    byte_count = 0
    for rows in row_chunks(public_rows(db, region)):
        member, metadata = make_member(rows)
        if len(member) > BUNDLE_BYTES:
            raise ValueError(f'{region}: a compressed chunk exceeds the range bundle size')
        if len(bundle) + len(member) > BUNDLE_BYTES:
            (destination / f'rows-{bundle_number:03d}.bin').write_bytes(bundle)
            bundle.clear()
            bundle_number += 1
        manifest['chunks'].append({
            'file': f'rows-{bundle_number:03d}.bin', 'offset': len(bundle), 'length': len(member), **metadata,
        })
        bundle.extend(member)
        row_count += len(rows)
        byte_count += len(member)
        if len(manifest['chunks']) % 100 == 0:
            print(f'{region}: packed {row_count:,} of {count:,} records', flush=True)
    if row_count != count:
        raise ValueError(f'{region}: read {row_count:,} of {count:,} expected records')
    (destination / f'rows-{bundle_number:03d}.bin').write_bytes(bundle)
    manifest_data = gzip.compress(json.dumps(manifest, separators=(',', ':')).encode(), compresslevel=5, mtime=0)
    for index in {0, len(manifest['chunks']) // 2, len(manifest['chunks']) - 1}:
        chunk = manifest['chunks'][index]
        with (destination / chunk['file']).open('rb') as pack:
            pack.seek(chunk['offset'])
            decoded = json.loads(gzip.decompress(pack.read(chunk['length'])))
        if len(decoded) != chunk['count'] or any(record['region'] != region for _, record in decoded):
            raise ValueError(f'{region}: output round-trip failed at chunk {index}')
    (destination / 'manifest.json.gz').write_bytes(manifest_data)
    print(f'{region}: {row_count:,} records, {len(manifest["chunks"]):,} chunks, '
          f'{bundle_number + 1:,} bundles, {byte_count + len(manifest_data):,} bytes', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, default=default_db(), help='Public regional homes SQLite database')
    parser.add_argument('--output', type=Path, required=True, help='Directory for the new regional bundles')
    parser.add_argument('--region', choices=COUNTIES, action='append', help='Pack only the selected region')
    args = parser.parse_args()
    with closing(sqlite3.connect(args.database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('BEGIN')
        for region in args.region or COUNTIES:
            write_region(db, region, args.output)


if __name__ == '__main__':
    main()
