import { packedCursor, searchPacked } from './packed.mjs';

const listingLinks = {
  'ny-metro': [{ label: 'OneKey MLS', url: 'https://www.onekeymls.com/' }, { label: 'Citysnap', url: 'https://www.citysnap.com/' }],
  broward: [{ label: 'South Florida MLS', url: 'https://www.sfpropertysearch.com/en' }],
};
const propertyTypes = new Set(['single_family', 'townhouse', 'condo', 'coop', 'multifamily', 'residential']);
const streetAliases = new Map(Object.entries({ street: 'st', avenue: 'ave', road: 'rd', drive: 'dr', boulevard: 'blvd',
  court: 'ct', lane: 'ln', place: 'pl', terrace: 'ter', circle: 'cir', north: 'n', south: 's', east: 'e', west: 'w',
  northeast: 'ne', northwest: 'nw', southeast: 'se', southwest: 'sw' }));
const unitWords = new Set(['apt', 'apartment', 'unit', 'suite']);
const addressWords = new Set(streetAliases.values());
const headers = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Methods': 'GET, OPTIONS',
  'Content-Type': 'application/json; charset=utf-8',
  'Cache-Control': 'no-store',
};

function json(result, status = 200) {
  return new Response(JSON.stringify(result), { status, headers });
}

export function searchArgs(params) {
  const p_region = params.get('region');
  const p_mode = params.get('mode') ?? 'all';
  const p_property_type = params.get('propertyType') || null;
  const query = params.get('q') ?? '';
  const p_after = params.get('cursor') ?? '';
  const rawLimit = params.get('limit') ?? '25';
  const p_limit = Number(rawLimit);
  const rawBounds = params.get('bbox');
  const bounds = rawBounds ? rawBounds.split(',') : null;
  const p_bounds = bounds?.map(Number) ?? null;
  if (!Object.hasOwn(listingLinks, p_region) || !['all', 'for-sale'].includes(p_mode) ||
      (p_property_type && !propertyTypes.has(p_property_type))) throw new Error('Invalid region, display mode or property type');
  if (query.length > 160 || (p_after && (p_after.length > 180 || !/^(?:[A-Za-z0-9:_.-]|%[0-9A-Fa-f]{2})+$/.test(p_after)))) {
    throw new Error('Invalid search text or cursor');
  }
  if (!/^\d{1,2}$/.test(rawLimit) || p_limit < 1 || p_limit > 50) throw new Error('Limit must be between 1 and 50');
  if (p_bounds && (p_bounds.length !== 4 || bounds.some(item => !item.trim()) ||
      !(-180 <= p_bounds[0] && p_bounds[0] < p_bounds[2] && p_bounds[2] <= 180 &&
        -90 <= p_bounds[1] && p_bounds[1] < p_bounds[3] && p_bounds[3] <= 90))) throw new Error('Invalid map bounds');

  const words = query.normalize('NFKD').toLowerCase().replaceAll('ß', 'ss').replace(/\p{Mark}/gu, '').match(/[a-z0-9]+/g) ?? [];
  const tokens = words.filter(word => !unitWords.has(word)).map(word => streetAliases.get(word) ?? word);
  const houseNumber = query.match(/^\s*(\d+[A-Za-z]?(?:[-/]\d+[A-Za-z]?)?)\s+(?=\S)/)?.[1];
  let exactCount = 0;
  if (houseNumber && tokens.length > 1 && (!/^\d{5}$/.test(houseNumber) || tokens.slice(1).some(token => addressWords.has(token)))) {
    exactCount = houseNumber.split(/[-/]/).length;
  }
  const p_terms = tokens.length ? tokens.map((token, index) => index < exactCount ? token : `${token}:*`).join(' & ') : null;
  return { p_region, p_mode, p_property_type, p_terms, p_after, p_limit, p_bounds };
}

export async function handleRegionalSearch(request, { url, serviceRole, snapshotPrefix, fetchImpl = fetch }) {
  if (request.method === 'OPTIONS') return new Response(null, { status: 204, headers });
  if (request.method !== 'GET') return json({ error: 'Use GET for property search.' }, 405);
  const params = new URL(request.url).searchParams;
  let args;
  let cursor;
  try {
    args = searchArgs(params);
    if (snapshotPrefix) cursor = packedCursor(args.p_after);
  } catch (error) {
    return json({ error: error.message }, 400);
  }
  const unavailable = () => json({ error: 'Regional property data is temporarily unavailable.', listingLinks: listingLinks[args.p_region] }, 503);
  if (!url || !serviceRole) return unavailable();

  try {
    if (snapshotPrefix) {
      const data = await searchPacked(args, cursor, { url, serviceRole, snapshotPrefix, fetchImpl });
      return json({ ...data, listingLinks: listingLinks[args.p_region] });
    }
    const result = await fetchImpl(`${url}/rest/v1/rpc/buggy_search_regional_homes`, {
      method: 'POST',
      headers: { apikey: serviceRole, Authorization: `Bearer ${serviceRole}`, 'Content-Type': 'application/json' },
      body: JSON.stringify(args),
      redirect: 'error',
      signal: AbortSignal.timeout(6000),
    });
    if (!result.ok) return unavailable();
    const data = await result.json();
    if (!Array.isArray(data?.homes) || !Array.isArray(data?.coverage)) return unavailable();
    return json({ ...data, listingLinks: listingLinks[args.p_region] });
  } catch {
    return unavailable();
  }
}
