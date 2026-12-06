import assert from 'node:assert/strict';
import { test } from 'node:test';
import { gzipSync } from 'node:zlib';
import { handleRegionalSearch } from '../supabase/functions/regional-homes/search.mjs';

const fn = 'https://preview.example/functions/v1/regional-homes';
const read = (fixture, query) => handleRegionalSearch(new Request(`${fn}?region=ny-metro&${query}`), fixture);

function setBloom(bytes, token) {
  let hash = 2166136261;
  for (const symbol of token) hash = Math.imul(hash ^ symbol.charCodeAt(0), 16777619) >>> 0;
  const step = (hash >>> 16) | 1;
  for (let i = 0; i < 4; i += 1) {
    const bit = (hash + i * step) & 32767;
    bytes[bit >>> 3] |= 1 << (bit & 7);
  }
}

function chunkBloom(rows, extraTerms) {
  const bytes = new Uint8Array(4096);
  for (const terms of [...rows.map(row => row[0]), ...extraTerms]) {
    for (const token of terms.split(' ')) {
      setBloom(bytes, `=${token}`);
      for (let end = 1; end <= token.length; end += 1) setBloom(bytes, `^${token.slice(0, end)}`);
    }
  }
  return Buffer.from(bytes).toString('base64');
}

function fixture(groups, { fallback200 = false, wrongRange = false, flatManifest = false } = {}) {
  const members = groups.map(({ rows }) => gzipSync(JSON.stringify(rows)));
  const bundle = Buffer.concat(members);
  let offset = 0;
  const chunks = groups.map(({ rows, types, bounds, terms = [] }, index) => {
    const member = members[index];
    const chunk = { file: 'rows-000.bin', offset, length: member.length, count: rows.length, bounds, types,
      bloom: chunkBloom(rows, terms) };
    offset += member.length;
    return chunk;
  });
  const count = groups.reduce((total, chunk) => total + chunk.rows.length, 0);
  const mapped = groups.reduce((total, chunk) => total + (chunk.bounds ? chunk.rows.length : 0), 0);
  const manifest = JSON.stringify({ version: 1, chunks, count, coverage: [{ county: 'Queens', records: count, mapped }] });
  const requests = [];
  const base = 'https://preview.example/storage/v1/object/authenticated/buggy-regional-records/version-1/ny-metro';
  const config = { url: 'https://preview.example', serviceRole: 'fixture-secret', snapshotPrefix: 'version-1', requests };
  config.fetchImpl = (url, options) => {
    assert.equal(options.redirect, 'error');
    assert.equal(options.headers.Authorization, 'Bearer fixture-secret');
    assert.equal(options.headers.apikey, 'fixture-secret');
    requests.push({ url, range: options.headers.Range });
    if (url === `${base}/manifest.json.gz`) return new Response(flatManifest ? manifest : gzipSync(manifest));
    assert.equal(url, `${base}/rows-000.bin`);
    const [, first, last] = /^bytes=(\d+)-(\d+)$/.exec(options.headers.Range);
    if (fallback200) return new Response(bundle, { headers: { 'Content-Length': String(bundle.length) } });
    return new Response(bundle.subarray(Number(first), Number(last) + 1), {
      status: 206, headers: { 'Content-Range': `bytes ${wrongRange ? 0 : first}-${wrongRange ? 1 : last}/${bundle.length}` },
    });
  };
  return config;
}

const home = (id, propertyType = 'single_family', longitude = -73.8, latitude = 40.7) => ({ id, propertyType, longitude, latitude });
const group = (rows, types = 1, bounds = [-73.9, 40.6, -73.7, 40.8], terms = []) => ({ rows, types, bounds, terms });

test('packed search limits its fetches, applies all filters and paginates with no skipped matches', async () => {
  const config = fixture([
    group([['220 10 example street queens', home('excluded-prefix')]]),
    group([
      ['22 10 example street queens', home('a')],
      ['22 10 example street queens', home('excluded-type', 'condo')],
      ['22 10 example street queens', home('excluded-bbox', 'single_family', -73.87)],
      ['22 10 example street queens', home('b')],
    ], 5),
    group([['22 10 example street queens', home('c')]]),
    group([['22 10 example street queens', home('excluded-chunk')]], 4, [-73.9, 40.6, -73.7, 40.8]),
  ]);
  const q = 'q=22-10+example&propertyType=single_family&bbox=-73.85,40,-73.75,41&limit=2';
  const first = await read(config, q);
  assert.equal(first.status, 200);
  const payload = await first.json();
  assert.deepEqual(payload.homes.map(record => record.id), ['a', 'b']);
  assert.equal(payload.nextCursor, 's2.0');
  assert.equal(payload.listingStatus, 'unavailable');
  assert.equal(payload.coverage[0].records, 7);
  assert.equal(config.requests.length, 2);
  const second = await (await read(config, `${q}&cursor=${payload.nextCursor}`)).json();
  assert.deepEqual(second.homes.map(record => record.id), ['c']);
  assert.equal(second.nextCursor, null);
  assert.equal(config.requests.filter(request => request.url.endsWith('manifest.json.gz')).length, 1);
  const listing = await (await read(config, 'mode=for-sale')).json();
  assert.deepEqual(listing.homes, []);
  assert.ok(listing.listingLinks.some(link => link.label === 'OneKey MLS'));
  assert.equal(config.requests.length, 3);
});

test('empty candidate pages return a cursor, then consume only remaining chunks', async () => {
  const falsePositives = Array.from({ length: 16 }, (_, i) => group([['alpha place', home(String(i))]], 1, null, ['needle']));
  const config = fixture([...falsePositives, group([['needle place', home('matched')]])]);
  const first = await (await read(config, 'q=needle')).json();
  assert.deepEqual(first.homes, []);
  assert.equal(first.nextCursor, 's16.0');
  assert.equal(config.requests.length, 17);
  const next = await (await read(config, `q=needle&cursor=${first.nextCursor}`)).json();
  assert.deepEqual(next.homes.map(record => record.id), ['matched']);
  assert.equal(next.nextCursor, null);
  assert.equal(config.requests.length, 18);
});

test('bounded full body fallback reads the requested member and unsupported byte ranges fail closed', async () => {
  const groups = [group([['alpha drive', home('first')]]), group([['beta drive', home('second')]])];
  const fallback = await (await read(fixture(groups, { fallback200: true, flatManifest: true }), 'q=bet')).json();
  assert.deepEqual(fallback.homes.map(record => record.id), ['second']);
  const wrong = await read(fixture(groups, { wrongRange: true }), 'q=bet');
  assert.equal(wrong.status, 503);
  const malformed = await read(fixture(groups), 'cursor=not-a-packed-cursor');
  assert.equal(malformed.status, 400);
  assert.ok(!JSON.stringify(await wrong.json()).includes('fixture-secret'));
});
