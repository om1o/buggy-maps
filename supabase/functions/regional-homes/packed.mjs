const propertyTypes = ['single_family', 'townhouse', 'condo', 'coop', 'multifamily', 'residential'];
const bundleLimit = 4 * 1024 * 1024;
const manifestLimit = 16 * 1024 * 1024;
const chunkBudget = 16;
const cursorPattern = /^s(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,4})$/;
const caches = new WeakMap();

export function packedCursor(value) {
  if (!value) return [0, 0];
  const match = cursorPattern.exec(value);
  if (!match) throw new Error('Invalid search cursor');
  return [Number(match[1]), Number(match[2])];
}

async function readBytes(stream, limit, expectedLength) {
  if (!stream) throw new Error('Missing catalog response body');
  if (expectedLength !== null && expectedLength !== undefined &&
      (!/^\d+$/.test(expectedLength) || Number(expectedLength) > limit)) {
    await stream.cancel();
    throw new Error('Catalog response is too large');
  }
  const reader = stream.getReader();
  const chunks = [];
  let size = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.length;
      if (size > limit) {
        await reader.cancel();
        throw new Error('Catalog response is too large');
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }
  const bytes = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.length;
  }
  return bytes;
}

async function unpack(bytes, limit, allowDecoded = false) {
  if (bytes[0] === 31 && bytes[1] === 139) {
    bytes = await readBytes(new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip')), limit);
  } else if (!allowDecoded) {
    throw new Error('Catalog chunk is not gzip');
  }
  return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes));
}

function validBounds(bounds) {
  return Array.isArray(bounds) && bounds.length === 4 && bounds.every(Number.isFinite) &&
    -180 <= bounds[0] && bounds[0] <= bounds[2] && bounds[2] <= 180 &&
    -90 <= bounds[1] && bounds[1] <= bounds[3] && bounds[3] <= 90;
}

function compileManifest(manifest) {
  if (manifest?.version !== 1 || !Array.isArray(manifest.coverage) || !Array.isArray(manifest.chunks) ||
      !Number.isSafeInteger(manifest.count) || manifest.count < 1 || manifest.chunks.length > 20000 ||
      manifest.coverage.some(item => typeof item?.county !== 'string' || !Number.isSafeInteger(item.records) ||
        !Number.isSafeInteger(item.mapped) || item.records < 0 || item.mapped < 0 || item.mapped > item.records) ||
      manifest.coverage.reduce((count, item) => count + item.records, 0) !== manifest.count) {
    throw new Error('Invalid catalog manifest');
  }
  const chunks = manifest.chunks.map(chunk => {
    if (!/^rows-[0-9]{3,5}\.bin$/.test(chunk?.file) || !Number.isSafeInteger(chunk.offset) || chunk.offset < 0 ||
        !Number.isSafeInteger(chunk.length) || chunk.length < 16 || chunk.offset + chunk.length > bundleLimit ||
        !Number.isSafeInteger(chunk.count) || chunk.count < 1 || chunk.count > 5000 ||
        !Number.isInteger(chunk.types) || chunk.types < 1 || chunk.types > 63 ||
        (chunk.bounds !== null && !validBounds(chunk.bounds)) || typeof chunk.bloom !== 'string' || chunk.bloom.length !== 5464) {
      throw new Error('Invalid catalog chunk descriptor');
    }
    const bits = atob(chunk.bloom);
    if (bits.length !== 4096) throw new Error('Invalid catalog search filter');
    const bloom = new Uint8Array(bits.length);
    for (let offset = 0; offset < bits.length; offset += 1) bloom[offset] = bits.charCodeAt(offset);
    return { ...chunk, bloom };
  });
  if (chunks.reduce((count, chunk) => count + chunk.count, 0) !== manifest.count) {
    throw new Error('Incomplete catalog manifest');
  }
  return { coverage: manifest.coverage, chunks };
}

async function getManifest(base, auth, fetchImpl) {
  const cache = caches.get(fetchImpl) ?? new Map();
  caches.set(fetchImpl, cache);
  const now = Date.now();
  const cached = cache.get(base);
  if (cached && cached.expires > now) return cached.loading;
  for (const [key, item] of cache) if (item.expires <= now) cache.delete(key);
  if (cache.size >= 4) cache.delete(cache.keys().next().value);

  const loading = (async () => {
    const response = await fetchImpl(`${base}/manifest.json.gz`, {
      headers: auth, redirect: 'error', signal: AbortSignal.timeout(6000),
    });
    if (!response.ok) throw new Error('Catalog manifest is unavailable');
    const bytes = await readBytes(response.body, manifestLimit, response.headers.get('Content-Length'));
    return compileManifest(await unpack(bytes, manifestLimit, true));
  })();
  cache.set(base, { expires: now + 120000, loading });
  try {
    return await loading;
  } catch (error) {
    if (cache.get(base)?.loading === loading) cache.delete(base);
    throw error;
  }
}

function bloomBits(value) {
  let hash = 2166136261;
  for (let i = 0; i < value.length; i += 1) hash = Math.imul(hash ^ value.charCodeAt(i), 16777619) >>> 0;
  const step = (hash >>> 16) | 1;
  return Array.from({ length: 4 }, (_, i) => (hash + i * step) & 32767);
}

function intersects(bounds, query) {
  return bounds && bounds[0] <= query[2] && bounds[2] >= query[0] && bounds[1] <= query[3] && bounds[3] >= query[1];
}

async function getChunk(base, chunk, auth, fetchImpl, signal, fullBundles) {
  const end = chunk.offset + chunk.length - 1;
  let bytes;
  if (fullBundles.has(chunk.file)) {
    bytes = fullBundles.get(chunk.file).subarray(chunk.offset, end + 1);
  } else {
    const response = await fetchImpl(`${base}/${chunk.file}`, {
      headers: { ...auth, Range: `bytes=${chunk.offset}-${end}` }, redirect: 'error', signal,
    });
    if (response.status === 206) {
      const range = /^bytes (\d+)-(\d+)\/(\d+|\*)$/.exec(response.headers.get('Content-Range') ?? '');
      if (!range || Number(range[1]) !== chunk.offset || Number(range[2]) !== end ||
          (range[3] !== '*' && Number(range[3]) <= end)) {
        await response.body?.cancel();
        throw new Error('Catalog response has an invalid byte range');
      }
      bytes = await readBytes(response.body, chunk.length, response.headers.get('Content-Length'));
    } else if (response.status === 200) {
      const bundle = await readBytes(response.body, bundleLimit, response.headers.get('Content-Length'));
      if (fullBundles.size >= 2) fullBundles.delete(fullBundles.keys().next().value);
      fullBundles.set(chunk.file, bundle);
      bytes = bundle.subarray(chunk.offset, end + 1);
    } else {
      await response.body?.cancel();
      throw new Error('Catalog chunk is unavailable');
    }
  }
  if (bytes.length !== chunk.length) throw new Error('Incomplete catalog byte range');
  const rows = await unpack(bytes, bundleLimit);
  if (!Array.isArray(rows) || rows.length !== chunk.count) throw new Error('Incomplete catalog chunk');
  return rows;
}

function rowMatches(record, terms, filters, query) {
  if (!record || typeof terms !== 'string') throw new Error('Invalid catalog record');
  if (filters.p_property_type && filters.p_property_type !== record.propertyType) return false;
  const bounds = filters.p_bounds;
  if (bounds && (!Number.isFinite(record.longitude) || !Number.isFinite(record.latitude) ||
      record.longitude < bounds[0] || record.longitude > bounds[2] || record.latitude < bounds[1] || record.latitude > bounds[3])) {
    return false;
  }
  if (!query.length) return true;
  const tokens = terms.split(' ');
  return query.every(({ prefix, token }) => tokens.some(word => prefix ? word.startsWith(token) : word === token));
}

export async function searchPacked(filters, cursor, { url, serviceRole, snapshotPrefix, fetchImpl }) {
  if (!/^[a-z0-9][a-z0-9_.-]{0,80}$/i.test(snapshotPrefix) || snapshotPrefix.endsWith('.')) {
    throw new Error('Invalid catalog snapshot path');
  }
  const base = `${url.replace(/\/$/, '')}/storage/v1/object/authenticated/buggy-regional-records/${snapshotPrefix}/${filters.p_region}`;
  const auth = { apikey: serviceRole, Authorization: `Bearer ${serviceRole}` };
  const deadline = AbortSignal.timeout(9500);
  const { coverage, chunks } = await getManifest(base, auth, fetchImpl);
  const homes = [];
  const result = (nextCursor = null) => ({ homes, nextCursor, coverage, listingStatus: 'unavailable' });
  if (filters.p_mode === 'for-sale') return result();

  const query = filters.p_terms?.split(' & ').map(term => {
    const prefix = term.endsWith(':*');
    const token = prefix ? term.slice(0, -2) : term;
    return { prefix, token, bits: bloomBits((prefix ? '^' : '=') + token) };
  }) ?? [];
  const propertyMask = filters.p_property_type ? 1 << propertyTypes.indexOf(filters.p_property_type) : 63;
  const candidates = [];
  for (let index = cursor[0]; index < chunks.length && candidates.length <= chunkBudget; index += 1) {
    const chunk = chunks[index];
    if (!(chunk.types & propertyMask) || (filters.p_bounds && !intersects(chunk.bounds, filters.p_bounds)) ||
        query.some(({ bits }) => bits.some(bit => !(chunk.bloom[bit >>> 3] & (1 << (bit & 7)))))) continue;
    const row = index === cursor[0] ? cursor[1] : 0;
    if (row < chunk.count) candidates.push({ chunk, index, row });
  }

  const fullBundles = new Map();
  let scanned = 0;
  while (scanned < Math.min(candidates.length, chunkBudget)) {
    const batchSize = scanned === 0 ? 1 : 4;
    const batch = candidates.slice(scanned, Math.min(scanned + batchSize, chunkBudget));
    const data = await Promise.all(batch.map(({ chunk }) => getChunk(base, chunk, auth, fetchImpl, deadline, fullBundles)));
    for (let entry = 0; entry < batch.length; entry += 1) {
      const { index, row } = batch[entry];
      const rows = data[entry];
      for (let i = row; i < rows.length; i += 1) {
        const [terms, record] = rows[i];
        if (!rowMatches(record, terms, filters, query)) continue;
        if (homes.length === filters.p_limit) return result(`s${index}.${i}`);
        homes.push(record);
      }
    }
    scanned += batch.length;
    if (homes.length === filters.p_limit) break;
  }
  const next = candidates[scanned];
  return result(next ? `s${next.index}.${next.row}` : null);
}
