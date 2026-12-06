import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { test } from 'node:test';
import { pathToFileURL } from 'node:url';
import { handleRegionalSearch } from '../supabase/functions/regional-homes/search.mjs';

const pglitePath = process.argv[2];

test('Edge handler validates public input, uses the private RPC and retains source links on failure', async () => {
  const fnUrl = 'https://preview.example/functions/v1/regional-homes';
  const config = { url: 'https://preview.example', serviceRole: 'fixture-test-secret' };
  const good = new Request(`${fnUrl}?region=ny-metro&mode=for-sale&q=22-10+Camión&bbox=-74,40,-73,41&limit=20`);
  const payload = { homes: [], coverage: [], nextCursor: null, listingStatus: 'unavailable' };
  const result = await handleRegionalSearch(good, { ...config, fetchImpl: async (url, request) => {
    assert.equal(url, 'https://preview.example/rest/v1/rpc/buggy_search_regional_homes');
    assert.equal(request.headers.Authorization, 'Bearer fixture-test-secret');
    assert.deepEqual(JSON.parse(request.body), {
      p_region: 'ny-metro', p_mode: 'for-sale', p_property_type: null, p_terms: '22 & 10 & camion:*',
      p_after: '', p_limit: 20, p_bounds: [-74, 40, -73, 41],
    });
    return Response.json(payload);
  } });
  assert.equal(result.status, 200);
  assert.equal(result.headers.get('Access-Control-Allow-Origin'), '*');
  assert.equal((await result.json()).listingLinks[0].label, 'OneKey MLS');
  assert.equal((await handleRegionalSearch(good, {})).status, 503);
  for (const input of ['region=other', 'region=broward&bbox=NaN,0,3,4', 'region=broward&limit=51', 'region=broward&cursor=unsupported%2Fescape']) {
    assert.equal((await handleRegionalSearch(new Request(`${fnUrl}?${input}`), {})).status, 400);
  }
  assert.equal((await handleRegionalSearch(new Request(fnUrl, { method: 'OPTIONS' }), {})).status, 204);
  assert.equal((await handleRegionalSearch(new Request(fnUrl, { method: 'POST' }), {})).status, 405);
});

test('Supabase migration, region-scoped queries and nonpublic table privileges', { skip: !pglitePath }, async () => {
  const { PGlite } = await import(pathToFileURL(resolve(pglitePath)).href);
  const db = new PGlite();
  await db.exec('create role anon; create role authenticated; create role service_role bypassrls;');
  try {
    await db.exec(await readFile(new URL('../supabase/migrations/20261206203606_regional_home_index.sql', import.meta.url), 'utf8'));
    const record = { id: 'ny:1', address: '22-10 Example Avenue', assessedValueUsd: 800000 };
    await db.query(`insert into regional_homes.home (id,region,county,property_type,longitude,latitude,record,terms)
      values ('ny:1','ny-metro','Queens','single_family',-73.85,40.72,$1,'22 10 example avenue queens 11375')`, [record]);
    await db.exec(`insert into regional_homes.coverage values ('ny-metro','Queens',1,1,null,2025);`);

    const query = async (region, mode = 'all', type = null, terms = null, after = '', limit = 25, bounds = null) =>
      (await db.query('select public.buggy_search_regional_homes($1,$2,$3,$4,$5,$6,$7) as result', [region, mode, type, terms, after, limit, bounds])).rows[0].result;
    await db.exec('set role anon');
    await assert.rejects(() => query('ny-metro'), /permission denied/);
    await assert.rejects(() => db.query('select * from regional_homes.home'), /permission denied/);
    await db.exec('reset role; set role service_role');
    assert.deepEqual((await query('ny-metro', 'all', 'single_family', '22:* & exam:*', '', 25, [-74,40,-73,41])).homes, [record]);
    assert.equal((await query('ny-metro')).coverage[0].sourceYear, 2025);
    assert.deepEqual((await query('broward')).homes, []);
    assert.deepEqual((await query('ny-metro','all',null,null,'ny:1')).homes, []);
    assert.equal((await query('ny-metro', 'for-sale')).listingStatus, 'unavailable');
    await db.exec(`reset role;
      insert into regional_homes.listing_feed values ('rebny','ny-metro',now()-interval '1 hour',now()+interval '1 hour');
      insert into regional_homes.listing (region,provider,id,county,property_type,terms,home_id,record) values
        ('ny-metro','rebny','mls:rebny:01','Queens','single_family','22 10 example','ny:1','{"listing":{"askingPriceUsd":945000}}'),
        ('ny-metro','rebny','mls:rebny:02','Queens','single_family','60 example',null,'{"id":"mls:rebny:02","listingOnly":true,"listing":{"askingPriceUsd":915000}}');
      set role service_role;`);
    const first = await query('ny-metro','for-sale',null,null,'',1);
    assert.equal(first.listingStatus, 'available');
    assert.equal(first.nextCursor, 'mls:rebny:02');
    const second = await query('ny-metro','for-sale',null,null,first.nextCursor,1);
    assert.equal(second.homes[0].listing.askingPriceUsd, 945000);
    assert.equal(second.homes[0].assessedValueUsd, 800000);
    await db.exec(`reset role;
      update regional_homes.home set longitude=null, latitude=null;
      update regional_homes.listing set longitude=-73.85, latitude=40.72,
        record=record || '{"sourceUrl":"https://example.org/listing"}' where home_id is not null;
      set role service_role;`);
    const mapped = await query('ny-metro','for-sale',null,'22 & 10 & exam:*','',25,[-74,40,-73,41]);
    assert.equal(mapped.homes[0].locationSourceUrl, 'https://example.org/listing');
    assert.equal(mapped.homes[0].latitude, 40.72);
    await db.exec(`reset role; update regional_homes.listing_feed set valid_until=now()-interval '30 minutes'; set role service_role;`);
    assert.deepEqual((await query('ny-metro','for-sale')).homes, []);
  } finally {
    await db.close();
  }
});
