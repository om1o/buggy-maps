"""Verify the regional index, approved listing workflow and local search with synthetic data."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from regional_homes import SCHEMA, import_homes, put_listings, search


def ndjson(*rows):
    return [json.dumps(row) for row in rows]


def home(id, address, **fields):
    base = dict(id=id, address=address, region='ny-metro', county='Queens', state='NY', zip='11375',
                propertyType='single_family', recordLevel='parcel', sourceYear=2026, sourceDate='2026-08-06',
                city='Forest Hills', latitude=40.72, longitude=-73.85, sourceUrl='https://example.org/roll',
                assessedValueUsd=800_000)
    return {**base, **fields}


class RegionalHomesTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / 'homes.sqlite3'
        self.rows = [home('ny:1', '22-10 Example Avenue', parcelId='Q-123', owner='Private field'),
                     home('ny:2', '22 10 Example Avenue', parcelId='Q-456'),
                     home('ny:3', '25 Example Ave', unit='2A', lastSalePriceUsd=710_000, lastSaleMonth='2025-02')]
        with closing(sqlite3.connect(self.db)) as connection:
            connection.executescript(SCHEMA)
            import_homes(connection, ndjson(*self.rows), 'ny-metro', 'Queens')

    def lookup(self, **params):
        return search(self.db, {key: [value] for key, value in {'region': 'ny-metro', **params}.items()})

    def add_listings(self, *rows):
        now = datetime.now(timezone.utc)
        with closing(sqlite3.connect(self.db)) as connection:
            return put_listings(connection, ndjson(*rows), 'rebny', now.isoformat(), (now + timedelta(minutes=30)).isoformat())

    def listing(self, id, address, **fields):
        base = home(id, address)
        return {**base, 'status': 'Active', 'transactionType': 'sale', 'internetListingDisplay': True, 'internetAddressDisplay': True,
                'askingPriceUsd': 945_000, 'sourceUpdatedAt': '2026-01-01T07:00:00Z', **fields}

    def test_property_search_pagination_and_coverage(self):
        result = self.lookup(q='Forest Hills 11375', limit='2')
        self.assertEqual([item['id'] for item in result['homes']], ['ny:1', 'ny:2'])
        self.assertNotIn('owner', result['homes'][0])
        self.assertEqual(result['coverage'][0]['mapped'], 3)
        self.assertEqual(result['coverage'][0]['sourceYear'], 2026)
        self.assertEqual(self.lookup(cursor=result['nextCursor'])['homes'][0]['id'], 'ny:3')
        unit = self.lookup(q='25 Example Avenue Apt 2A')['homes'][0]
        self.assertEqual(unit['lastSaleMonth'], '2025-02')
        self.assertEqual(unit['lastSalePriceUsd'], 710_000)
        self.assertNotIn('lastSaleDate', unit)
        self.assertEqual(self.lookup(bbox='-74,40.6,-73.8,41')['homes'], self.lookup()['homes'])
        self.assertEqual(self.lookup(bbox='-73.8,40.6,-73.7,41')['homes'], [])
        self.assertEqual(self.lookup(region='broward')['homes'], [])
        self.assertEqual(self.lookup(mode='for-sale')['listingStatus'], 'unavailable')
        self.assertEqual(self.lookup(mode='for-sale')['homes'], [])
        with self.assertRaises(ValueError):
            self.lookup(bbox='NaN,0,3,4')
        with self.assertRaises(ValueError):
            self.lookup(limit='5000')

    def test_failed_replacement_preserves_previous_snapshot_and_index(self):
        with closing(sqlite3.connect(self.db)) as connection:
            with self.assertRaises(sqlite3.IntegrityError):
                import_homes(connection, ndjson(self.rows[0], self.rows[0]), 'ny-metro', 'Queens')
        self.assertEqual(len(self.lookup(q='Example')['homes']), 3)

    def test_verified_match_standalone_withheld_and_stale_listings(self):
        self.assertEqual(self.add_listings(self.listing('A1', '22-10 Example Ave'),
                                         self.listing('A2', '25 Example Ave', unit='2B'),
                                         self.listing('A3', '26 Example Ave', internetAddressDisplay=False)), 2)
        result = self.lookup(mode='for-sale')
        self.assertEqual(result['listingStatus'], 'available')
        self.assertEqual([item['id'] for item in result['homes']], ['mls:rebny:A2', 'ny:1'])
        self.assertTrue(result['homes'][0]['listingOnly'])
        self.assertNotIn('assessedValueUsd', result['homes'][0])
        self.assertEqual(result['homes'][1]['listing']['askingPriceUsd'], 945_000)
        self.assertEqual(self.lookup(q='25 Example 2A', mode='for-sale')['homes'], [])
        with self.assertRaises(ValueError):
            self.add_listings(self.listing('A4', '22-10 Example Ave', transactionType=None))
        self.assertEqual(self.lookup(mode='for-sale')['homes'], result['homes'])
        with closing(sqlite3.connect(self.db)) as connection, connection:
            connection.execute("UPDATE listing_feed SET valid_until='2026-01-01T00:00:00+00:00'")
        self.assertEqual(self.lookup(mode='for-sale')['homes'], [])
        self.assertTrue(all('listing' not in row for row in self.lookup()['homes']))

    def test_complete_snapshot_removes_withdrawn_listings_and_excludes_rentals(self):
        self.assertEqual(self.add_listings(self.listing('A1', '22-10 Example Ave')), 1)
        self.assertEqual(self.add_listings(self.listing('A1', '22-10 Example Ave', status='Closed'),
                                         self.listing('R1', '25 Example Ave', transactionType='lease')), 0)
        result = self.lookup(mode='for-sale')
        self.assertEqual(result['listingStatus'], 'available')
        self.assertEqual(result['homes'], [])

    def test_matching_parcel_and_ambiguous_provider_records(self):
        self.add_listings(self.listing('A1', 'Other formatting 22-10', parcelId='Q-123'))
        self.assertEqual(self.lookup(mode='for-sale')['homes'][0]['id'], 'ny:1')
        self.add_listings(self.listing('A1', '22-10 Example Ave'), self.listing('A2', '22-10 Example Avenue'))
        self.assertEqual([row['id'] for row in self.lookup(mode='for-sale')['homes']], ['mls:rebny:A1', 'mls:rebny:A2'])
        self.assertNotIn('listing', self.lookup(cursor='ny:0')['homes'][0])

    def test_exact_house_number_and_listing_location_fallback(self):
        similar = [home(f'ny:{number}', f'{number} Test St') for number in range(100, 120)]
        exact = home('ny:exact', '10 Test St', latitude=None, longitude=None)
        with closing(sqlite3.connect(self.db)) as connection:
            import_homes(connection, ndjson(*similar, exact), 'ny-metro', 'Queens')
        self.assertEqual([row['id'] for row in self.lookup(q='10 Test Street')['homes']], ['ny:exact'])
        self.assertEqual(len(self.lookup(q='11375 Forest Hills')['homes']), 21)
        self.assertEqual(self.lookup(q='10 Test Street', bbox='-74,40.6,-73.8,41')['homes'], [])
        self.add_listings(self.listing('A1', '10 Test St', sourceUrl='https://example.org/listing'))
        mapped = self.lookup(q='10 Test Street', bbox='-74,40.6,-73.8,41', mode='for-sale')['homes'][0]
        self.assertEqual(mapped['id'], 'ny:exact')
        self.assertEqual(mapped['latitude'], 40.72)
        self.assertEqual(mapped['locationSourceUrl'], 'https://example.org/listing')


if __name__ == '__main__':
    unittest.main(verbosity=2)
