import { setupLanguage, setLanguage } from './language.js';

const copy = {
  skip: ['Skip to regional home search', 'Ir a la búsqueda de viviendas'],
  navigation: ['Main navigation', 'Navegación principal'],
  miami: ['Miami map', 'Mapa de Miami'],
  title: ['Explore regional homes', 'Explora las viviendas por región'],
  intro: [
    'Search public property records in the New York metro and Greater Fort Lauderdale. See current asking prices where verified listings are available.',
    'Consulta registros públicos de propiedades en el área metropolitana de Nueva York y el área de Fort Lauderdale. Consulta los precios actuales cuando haya anuncios verificados.'
  ],
  filters: ['Search regional homes', 'Buscar viviendas por región'],
  region: ['Region', 'Región'],
  nyMetro: ['New York Metro', 'Nueva York y alrededores'],
  broward: ['Greater Fort Lauderdale', 'Área de Fort Lauderdale'],
  query: ['Address, city or ZIP', 'Dirección, ciudad o código postal'],
  propertyType: ['Property type', 'Tipo de propiedad'],
  anyType: ['All types', 'Todos los tipos'],
  single_family: ['Single-family', 'Vivienda unifamiliar'],
  townhouse: ['Townhouse', 'Casa adosada'],
  condo: ['Condo', 'Condominio'],
  coop: ['Co-op', 'Cooperativa'],
  multifamily: ['Multifamily', 'Vivienda multifamiliar'],
  residential: ['Other residential', 'Otra propiedad residencial'],
  search: ['Search', 'Buscar'],
  listingFilter: ['Listing filter', 'Filtro de anuncios'],
  allHomes: ['All homes', 'Todas las viviendas'],
  forSale: ['For sale', 'En venta'],
  feedUnavailable: ['Live listings unavailable', 'Anuncios actualizados no disponibles'],
  feedAvailable: ['Live listing coverage', 'Cobertura de anuncios actualizados'],
  feedGaps: [
    'Coverage varies by provider and location.',
    'La cobertura varía según el proveedor y la ubicación.'
  ],
  map: ['Map', 'Mapa'],
  mapLabel: ['Map of property results', 'Mapa de propiedades encontradas'],
  mapNote: ['Pins show mapped records on this page.', 'Los marcadores indican los registros con ubicación de esta página.'],
  mapUnavailable: ['Map unavailable. Property records can still be searched below.', 'Mapa no disponible. Puedes buscar propiedades en los resultados.'],
  searchArea: ['Search this area', 'Buscar en esta zona'],
  clearArea: ['Clear map area', 'Quitar filtro del mapa'],
  zoomIn: ['Zoom in', 'Acercar'],
  zoomOut: ['Zoom out', 'Alejar'],
  closePopup: ['Close property preview', 'Cerrar vista previa de la propiedad'],
  results: ['Results', 'Resultados'],
  seeCoverage: ['View data coverage', 'Ver cobertura de datos'],
  retry: ['Try again', 'Reintentar'],
  pagination: ['Results pages', 'Páginas de resultados'],
  previous: ['Previous', 'Anterior'],
  next: ['Next', 'Siguiente'],
  coverage: ['Data coverage and sources', 'Cobertura y fuentes de datos'],
  coverageNote: [
    'Counts reflect the latest import in each county. A single record may represent a parcel, building or unit. Only records with a known location appear on the map.',
    'Los totales corresponden a la última importación de cada condado. Un registro puede representar una parcela, un edificio o una unidad. El mapa solo muestra registros con ubicación conocida.'
  ],
  county: ['County', 'Condado'],
  records: ['Records', 'Registros'],
  mapped: ['Mapped', 'En el mapa'],
  gap: ['No records loaded', 'Sin registros cargados'],
  building: ['Building record', 'Registro del edificio'],
  parcel: ['Parcel record', 'Registro de la parcela'],
  unit: ['Unit record', 'Registro de la unidad'],
  listingOnly: ['Listing record', 'Registro del anuncio'],
  asking: ['Current asking price', 'Precio de oferta actual'],
  assessed: ['Assessed value', 'Valor fiscal'],
  sale: ['Recorded sale', 'Venta registrada'],
  recordSource: ['Property source', 'Fuente de la propiedad'],
  sources: ['Sources', 'Fuentes'],
  locationSource: ['Map location source', 'Fuente de la ubicación'],
  saleSource: ['Recorded sale source', 'Fuente de la venta registrada'],
  listingSource: ['Listing source', 'Fuente del anuncio'],
  sourceDate: ['Source date', 'Fecha de la fuente'],
  checked: ['Checked', 'Verificado'],
  showMap: ['Show on map', 'Mostrar en el mapa'],
  showRecord: ['Show property record', 'Ver registro de la propiedad'],
  mapFiltered: ['Map area applied.', 'Filtro del mapa aplicado.'],
  empty: ['No matching homes.', 'No se encontraron viviendas.'],
  emptyMore: ['More records may match. Select Next to continue.', 'Puede haber más resultados. Selecciona Siguiente para continuar.'],
  noRecords: ['Property records have yet to be loaded for this region.', 'Todavía no hay registros de propiedades cargados para esta región.'],
  noLiveSearch: ['Live listing search is unavailable for this region.', 'La búsqueda de anuncios actualizados no está disponible en esta región.'],
  loading: ['Loading property records…', 'Cargando registros de propiedades…'],
  error: ['Property records could not load. Try again in a moment.', 'No se cargaron los registros de propiedades. Vuelve a intentarlo en un momento.']
};

const regions = {
  'ny-metro': {
    bounds: [[40.47, -74.30], [41.37, -71.82]],
    counties: ['Bronx', 'Kings', 'Nassau', 'New York', 'Queens', 'Richmond', 'Rockland', 'Suffolk', 'Westchester'],
    links: [{ label: 'OneKey MLS', url: 'https://www.onekeymls.com/' }, { label: 'Citysnap', url: 'https://www.citysnap.com/' }]
  },
  broward: {
    bounds: [[25.94, -80.89], [26.36, -80.06]],
    counties: ['Broward'],
    links: [{ label: 'South Florida Property Search', url: 'https://www.sfpropertysearch.com/en' }]
  }
};
const countyLabels = { Kings: 'Brooklyn (Kings)', 'New York': 'Manhattan (New York)', Richmond: 'Staten Island (Richmond)' };
const hostedAPI = 'https://wzykustudmsjbxugkrzu.supabase.co/functions/v1/regional-homes';
const localPreview = ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname);
const endpoint = window.BUGGY_REGIONAL_HOMES_API || (localPreview ? '/api/regional-homes' : hostedAPI);
const pageSize = 16;

const form = document.querySelector('#home-filters');
const region = document.querySelector('#region');
const resultsTitle = document.querySelector('#results-title');
const resultStatus = document.querySelector('#result-status');
const results = document.querySelector('#home-results');
const retry = document.querySelector('#retry');
const feedNotice = document.querySelector('#feed-notice');
const feedTitle = document.querySelector('#feed-title');
const feedExplanation = document.querySelector('#feed-explanation');
const listingLinks = document.querySelector('#listing-links');
const coverageRows = document.querySelector('#coverage-rows');
const searchMap = document.querySelector('#search-map');
const clearMap = document.querySelector('#clear-map');
const pager = document.querySelector('#pager');
const previous = document.querySelector('#previous');
const next = document.querySelector('#next');
const pageNumber = document.querySelector('#page-number');
const languageButton = document.querySelector('#language');

let language = setupLanguage();
let pending;
let page = 0;
let cursors = [null];
let boundingBox;
let filters;
let payload;
let status = 'loading';

const requestedRegion = new URLSearchParams(location.search).get('region');
if (Object.hasOwn(regions, requestedRegion)) region.value = requestedRegion;

const leaflet = window.L;
const map = leaflet?.map('home-map', {
  scrollWheelZoom: false, zoomAnimation: false, fadeAnimation: false, markerZoomAnimation: false, maxBoundsViscosity: 1
});
const markers = map && leaflet.featureGroup().addTo(map);
if (map) {
  leaflet.tileLayer('https://basemap.nationalmap.gov/arcgis/rest/services/USGSTopo/MapServer/tile/{z}/{y}/{x}', {
    attribution: '<a href="https://www.usgs.gov/the-national-map-data-delivery" rel="noopener noreferrer">USGS National Geospatial Program</a>',
    maxNativeZoom: 16, maxZoom: 19
  }).addTo(map);
  map.attributionControl.setPrefix(false);
  searchMap.disabled = false;
}

function t(key) {
  return copy[key]?.[language === 'es' ? 1 : 0] ?? '';
}

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function sourceLink(url, label) {
  let source;
  try { source = new URL(url); } catch { return null; }
  if (source.protocol !== 'https:' || source.username || source.password) return null;
  const link = node('a', label);
  link.href = source.href;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  return link;
}

function formatCount(value) {
  return new Intl.NumberFormat(language === 'es' ? 'es-US' : 'en-US').format(value);
}

function formatPrice(value) {
  if (!Number.isFinite(value) || value <= 0) return '';
  return new Intl.NumberFormat(language === 'es' ? 'es-US' : 'en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 0 }).format(value);
}

function formatDate(value, includeTime = false) {
  if (Number.isSafeInteger(value) && value >= 1900 && value <= 2100) return String(value);
  if (typeof value !== 'string' || !/^\d{4}/.test(value)) return '';
  if (/^\d{4}$/.test(value)) return value;
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return '';
  const options = /^\d{4}-\d{2}$/.test(value) ? { year: 'numeric', month: 'short', timeZone: 'UTC' } : {
    dateStyle: 'medium',
    timeStyle: includeTime ? 'short' : undefined,
    timeZone: includeTime ? 'America/New_York' : 'UTC'
  };
  return new Intl.DateTimeFormat(language === 'es' ? 'es-US' : 'en-US', options).format(date);
}

function pointFor(home) {
  if (!Number.isFinite(home.latitude) || !Number.isFinite(home.longitude)) return null;
  if (Math.abs(home.latitude) > 90 || Math.abs(home.longitude) > 180) return null;
  return [home.latitude, home.longitude];
}

function addFact(facts, key, value, className) {
  if (!value) return;
  const fact = node('div', undefined, className);
  fact.append(node('dt', t(key)), node('dd', value));
  facts.append(fact);
}

function renderHomes(homes, fit) {
  results.replaceChildren();
  markers?.clearLayers();
  for (const [index, home] of homes.entries()) {
    const card = node('li', undefined, 'home-record');
    const address = [home.address, home.unit].filter(Boolean).join(' · ');
    const point = pointFor(home);
    const listing = payload.listingStatus === 'available' ? home.listing : null;
    const listingOnly = home.listingOnly === true || home.recordLevel === 'listing';
    const asking = formatPrice(listing?.askingPriceUsd);
    const place = [[home.city, home.state].filter(Boolean).join(', '), home.zip].filter(Boolean).join(' ');
    const description = [place, t(home.propertyType), t(listingOnly ? 'listingOnly' : home.recordLevel)].filter(Boolean).join(' · ');
    const title = node('h3');
    title.tabIndex = -1;
    if (map && point) {
      const markerNumber = node('span', String(index + 1), 'map-index');
      markerNumber.setAttribute('aria-hidden', 'true');
      title.append(markerNumber);
    }
    title.append(address);
    card.append(title, node('p', description));

    const facts = node('dl', undefined, 'home-facts');
    const soldDate = formatDate(home.lastSaleDate || home.lastSaleMonth);
    const soldPrice = formatPrice(home.lastSalePriceUsd);
    addFact(facts, 'asking', asking, 'asking');
    addFact(facts, 'assessed', formatPrice(home.assessedValueUsd));
    addFact(facts, 'sale', [soldPrice, soldDate].filter(Boolean).join(' · '));
    if (facts.childElementCount) card.append(facts);

    const sourceDate = formatDate(home.sourceDate) || formatDate(home.sourceYear);
    if (sourceDate) card.append(node('p', `${t('sourceDate')} · ${sourceDate}`, 'listing-evidence'));
    if (listing) {
      const edited = formatDate(listing.sourceUpdatedAt);
      const checked = formatDate(listing.checkedAt, true);
      const verification = [
        t('forSale'), edited && `${t('sourceDate')} · ${edited}`, checked && `${t('checked')} · ${checked}`
      ].filter(Boolean).join(' · ');
      card.append(node('p', verification, 'listing-evidence'));
    }

    const actions = node('div', undefined, 'home-links');
    const official = sourceLink(home.sourceUrl, t(listingOnly ? 'listingSource' : 'recordSource'));
    const locationSource = home.locationSourceUrl !== home.sourceUrl && sourceLink(home.locationSourceUrl, t('locationSource'));
    const saleSource = home.lastSaleSourceUrl !== home.sourceUrl && sourceLink(home.lastSaleSourceUrl, t('saleSource'));
    const listingSource = (!listingOnly || listing?.sourceUrl !== home.sourceUrl) && sourceLink(listing?.sourceUrl, t('listingSource'));
    const sources = [official, locationSource, saleSource, listingSource].filter(Boolean);
    if (map && point) {
      const icon = leaflet.divIcon({
        html: node('span', String(index + 1)),
        className: asking ? 'home-pin is-listed' : 'home-pin',
        iconSize: [44, 44], iconAnchor: [22, 22]
      });
      const marker = leaflet.marker(point, { icon, title: address, alt: address }).addTo(markers);
      marker.getElement()?.setAttribute('aria-label', address);
      const popup = node('div');
      const resultLink = node('button', t('showRecord'));
      resultLink.type = 'button';
      resultLink.addEventListener('click', () => {
        map.closePopup();
        title.focus();
      });
      popup.append(node('h3', address, 'map-popup-address'), resultLink);
      marker.bindPopup(popup);
      marker.on('popupopen', ({popup: preview}) => {
        preview.getElement().querySelector('.leaflet-popup-close-button')?.setAttribute('aria-label', t('closePopup'));
      });
      const showMap = node('button', t('showMap'));
      showMap.type = 'button';
      showMap.addEventListener('click', () => {
        map.setView(point, Math.max(map.getZoom(), 15), { animate: false });
        marker.openPopup();
        resultLink.focus();
      });
      actions.append(showMap);
    }
    if (sources.length === 1) actions.append(sources[0]);
    if (sources.length > 1) {
      const disclosure = node('details', undefined, 'record-sources');
      const links = node('div');
      links.append(...sources);
      disclosure.append(node('summary', t('sources')), links);
      actions.append(disclosure);
    }
    if (actions.childElementCount) card.append(actions);
    results.append(card);
  }
  if (fit && markers?.getLayers().length) {
    map.fitBounds(markers.getBounds(), { maxZoom: 16, padding: [24, 24], animate: false });
  }
}

function renderCoverage(entries) {
  coverageRows.replaceChildren();
  const byCounty = new Map(entries.map(entry => [entry.county, entry]));
  for (const county of regions[filters.region].counties) {
    const entry = byCounty.get(county);
    const row = node('tr');
    const label = node('th', countyLabels[county] || county);
    label.scope = 'row';
    const date = formatDate(entry?.sourceDate) || formatDate(entry?.sourceYear);
    if (!entry?.records || date) label.append(node('small', entry?.records ? date : t('gap')));
    const records = Number.isSafeInteger(entry?.records) ? formatCount(entry.records) : '—';
    const mapped = Number.isSafeInteger(entry?.mapped) ? formatCount(entry.mapped) : '—';
    row.append(label, node('td', records), node('td', mapped));
    coverageRows.append(row);
  }
}

function renderFeed() {
  const available = payload?.listingStatus === 'available';
  feedNotice.hidden = status === 'loading';
  feedNotice.classList.toggle('feed-available', available);
  feedTitle.textContent = t(available ? 'feedAvailable' : 'feedUnavailable');
  feedExplanation.hidden = !available;
  feedExplanation.textContent = t('feedGaps');
  listingLinks.replaceChildren();
  const links = payload?.listingLinks?.length ? payload.listingLinks : regions[filters.region].links;
  for (const {url, label} of links) {
    const link = sourceLink(url, label);
    if (!link) continue;
    const item = node('li');
    item.append(link);
    listingLinks.append(item);
  }
}

function resultsMessage(count) {
  if (!count && filters.mode === 'for-sale' && payload.listingStatus !== 'available') return t('noLiveSearch');
  if (!count && !payload.coverage.some(entry => entry.records > 0)) return t('noRecords');
  if (!count && payload.nextCursor) return t('emptyMore');
  if (!count) return t('empty');
  const formatted = formatCount(count);
  if (language === 'es') return count === 1 ? '1 vivienda en esta página.' : `${formatted} viviendas en esta página.`;
  return count === 1 ? '1 home on this page.' : `${formatted} homes on this page.`;
}

function render({ fit = false } = {}) {
  const loading = status === 'loading';
  const ready = status === 'ready';
  const homes = ready ? payload.homes : [];
  let message = ready ? resultsMessage(homes.length) : t(status);
  if (ready && boundingBox) message += ` ${t('mapFiltered')}`;
  resultStatus.textContent = message;
  results.setAttribute('aria-busy', String(loading));
  retry.hidden = status !== 'error';
  clearMap.hidden = !boundingBox;
  previous.disabled = !ready || page < 1;
  next.disabled = !ready || !payload.nextCursor;
  pager.hidden = !ready || (previous.disabled && next.disabled);
  pageNumber.textContent = language === 'es' ? `Página ${formatCount(page + 1)}` : `Page ${formatCount(page + 1)}`;
  renderHomes(homes, fit);
  renderCoverage(payload?.coverage || []);
  renderFeed();
}

function localize() {
  document.title = language === 'es' ? 'Viviendas por región | Buggy Maps' : 'Regional homes | Buggy Maps';
  for (const element of document.querySelectorAll('[data-word]')) element.textContent = t(element.dataset.word);
  for (const element of document.querySelectorAll('[data-label]')) element.setAttribute('aria-label', t(element.dataset.label));
  for (const id of ['#home-link', '#miami-link']) document.querySelector(id).href = `./?lang=${language}`;
  languageButton.lang = language === 'es' ? 'en' : 'es';
  languageButton.textContent = language === 'es' ? 'English' : 'Español';
  const mapNote = document.querySelector('#map-note');
  if (!map) mapNote.textContent = t('mapUnavailable');
  for (const [selector, key] of [['.leaflet-control-zoom-in', 'zoomIn'], ['.leaflet-control-zoom-out', 'zoomOut']]) {
    const control = document.querySelector(selector);
    control?.setAttribute('title', t(key));
    control?.setAttribute('aria-label', t(key));
  }
}

async function load({ focus = false } = {}) {
  pending?.abort();
  const request = new AbortController();
  pending = request;
  status = 'loading';
  render();
  const timeout = window.setTimeout(() => request.abort(), 15000);
  try {
    const url = new URL(endpoint, location.href);
    const params = new URLSearchParams({ ...filters, limit: String(pageSize) });
    if (cursors[page]) params.set('cursor', cursors[page]);
    if (boundingBox) params.set('bbox', boundingBox);
    for (const [key, value] of params) if (value) url.searchParams.set(key, value);
    const response = await fetch(url, { signal: request.signal, headers: { Accept: 'application/json' } });
    if (!response.ok) throw new Error('Search unavailable');
    const data = await response.json();
    if (!Array.isArray(data.homes) || !Array.isArray(data.coverage)) throw new Error('Invalid search response');
    if (pending !== request) return;
    payload = data;
    status = 'ready';
  } catch {
    if (pending !== request) return;
    payload = null;
    status = 'error';
  } finally {
    window.clearTimeout(timeout);
  }
  render({ fit: !boundingBox });
  if (focus) {
    if (status === 'error') retry.focus();
    else resultsTitle.focus();
  }
}

function search({ resetMap = false, focus = false } = {}) {
  const values = new FormData(form);
  if (resetMap) boundingBox = undefined;
  if (!filters || filters.region !== region.value) {
    payload = null;
    if (map) {
      const bounds = leaflet.latLngBounds(regions[region.value].bounds);
      map.setMaxBounds(bounds.pad(0.45));
      map.fitBounds(bounds, { animate: false });
    }
  }
  filters = {
    region: region.value,
    q: String(values.get('q')).trim(),
    propertyType: String(values.get('propertyType')),
    mode: String(values.get('mode'))
  };
  page = 0;
  cursors = [null];
  load({ focus });
}

languageButton.addEventListener('click', () => {
  language = setLanguage(language === 'es' ? 'en' : 'es');
  localize();
  render();
});
form.addEventListener('submit', event => {
  event.preventDefault();
  search({ resetMap: true, focus: true });
});
form.addEventListener('change', event => {
  if (event.target.name === 'q') return;
  search({ resetMap: event.target === region });
});
searchMap.addEventListener('click', () => {
  const bounds = map.getBounds();
  boundingBox = [
    Math.max(-180, bounds.getWest()), Math.max(-90, bounds.getSouth()),
    Math.min(180, bounds.getEast()), Math.min(90, bounds.getNorth())
  ].map(coord => coord.toFixed(6)).join(',');
  search();
});
clearMap.addEventListener('click', () => {
  searchMap.focus();
  search({ resetMap: true });
});
retry.addEventListener('click', () => load({ focus: true }));
previous.addEventListener('click', () => {
  if (previous.disabled) return;
  page -= 1;
  load({ focus: true });
});
next.addEventListener('click', () => {
  if (next.disabled) return;
  page += 1;
  cursors[page] = payload.nextCursor;
  load({ focus: true });
});
document.querySelector('.coverage-jump').addEventListener('click', () => {
  document.querySelector('#coverage').open = true;
});

localize();
search();
