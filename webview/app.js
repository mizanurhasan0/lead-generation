// Every value from the data sources is untrusted: inserted with textContent, links checked.
'use strict';
const $ = id => document.getElementById(id);
const form = $('filters');
const fields = form.elements;
const SIZE = 50;
const TYPING_MS = 350;
const DEFAULTS = { has_phone: true, has_email: false, reliable: true };
const PICKS = ['Restaurant', 'Software firm', 'Pharmacy', 'Clinic', 'School', 'Clothing', 'Beauty salon',
  'Hotel', 'Real estate', 'Furniture', 'Marketing', 'Travel'];
const EXAMPLES = ['nearest software firm in Gulshan without website', 'gulshan e resturant jader website nai',
  'মিরপুর ১০ এ ফার্মেসি', 'best clinic in Dhanmondi with email', '4 star restaurant in Banani with 100+ reviews',
  'facebook ache website nai boutique', 'fast food mobile number ache except KFC and Pizza Hut'];
const PART_NAMES = { kind: 'Kind', name: 'Name', area: 'Area', website: 'Website', phone: 'Phone', email: 'Email',
  mobile: 'Phone', social: 'Social', rating: 'Rating', reviews: 'Reviews', exclude: 'Leave out', order: 'Order' };
// Options and the value that means "not set".
const CHECKS = ['has_phone', 'has_email', 'reliable', 'mobile_only', 'has_social'];
const CHOICES = { website: 'any', min_rating: '', min_reviews: '', exclude: '' };
const SAVED_KEY = 'savedSearches';
const SAVED_MAX = 20;
const SUGGEST_MS = 120;

// What the typed line asks for, from /understand. Options it switched on are remembered, so they
// switch off again when the words that asked for them are deleted; options set by hand stay.
let intent = null;
const fromWords = new Set();
let here = null;            // the browser's position, once the person allowed it
let locating = null;        // a pending position request
let offset = 0, only = '', run = null, timer = null;
let hints = [], hintAt = -1, hintRun = null, hintTimer = null;   // suggestions while typing

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}

function button(label, onClick, cls) {
  const node = el('button', label, cls);
  node.type = 'button';
  node.onclick = onClick;
  return node;
}

function link(parent, url, label) {
  if (!url || !/^https?:\/\//i.test(url)) return;
  const a = el('a', label);
  a.href = url; a.target = '_blank'; a.rel = 'noopener noreferrer';
  parent.append(a);
}

function km(value) {
  return value < 1 ? `${Math.round(value * 1000)} m` : `${value.toFixed(1)} km`;
}

// The search as the server reads it. The page address keeps only what was typed and chosen.
function filters() {
  const p = new URLSearchParams({ source: fields.source.value, sort: fields.sort.value });
  if (fields.q.value.trim()) p.set('q', fields.q.value.trim());
  if (only) p.set('only', only);
  for (const name of ['has_phone', 'has_email', 'mobile_only', 'has_social']) if (fields[name].checked) p.set(name, 'true');
  for (const [name, unset] of Object.entries(CHOICES)) {
    const value = fields[name].value.trim();
    if (value !== unset) p.set(name, value);
  }
  if (fields.reliable.checked) p.set('min_confidence', '0.7');
  return p;
}

function boardQuery(p) {
  const q = new URLSearchParams(p);
  q.delete('q');
  q.delete('website');
  if (fields.website.value === 'yes') q.set('has_website', 'true');
  if (fields.website.value === 'no') q.set('no_website', 'true');
  if (intent?.category) q.set('category', intent.category);
  if (intent?.text) q.set('text', intent.text);
  if (intent?.areas.length) q.set('areas', intent.areas.join(','));
  else if (here && fields.sort.value === 'distance') {
    q.set('near_lat', here.lat.toFixed(5));
    q.set('near_lng', here.lng.toFixed(5));
  }
  return q;
}

function restore() {
  const p = new URLSearchParams(location.search);
  const saved = p.has('source');
  // Links from before the single search box carried the kind and the area apart.
  fields.q.value = p.get('q') || [p.get('category'), p.get('text')].filter(Boolean).join(' ');
  fields.source.value = p.get('source') || 'all';
  fields.sort.value = p.get('sort') || 'priority';
  for (const name of ['has_phone', 'has_email']) fields[name].checked = saved ? p.get(name) === 'true' : DEFAULTS[name];
  for (const name of ['mobile_only', 'has_social']) fields[name].checked = p.get(name) === 'true';
  fields.website.value = p.get('website') || (p.get('no_website') === 'true' ? 'no' : 'any');
  for (const name of ['min_rating', 'min_reviews']) choose(name, p.get(name) || '');
  fields.exclude.value = p.get('exclude') || '';
  fields.reliable.checked = saved ? p.has('min_confidence') : DEFAULTS.reliable;
  only = p.get('only') || '';
}

// Pick a value in a list, adding it when the words asked for one the list does not offer.
function choose(name, value) {
  const select = fields[name];
  if (value && ![...select.options].some(o => o.value === value)) {
    const label = name === 'min_rating' ? `${value}+ stars` : `${Number(value).toLocaleString()}+ reviews`;
    select.append(new Option(label, value));
  }
  select.value = value;
}

// Let the typed words set the options they mention, and undo what they no longer mention.
function applyIntent() {
  const wants = {
    has_phone: intent?.has_phone === true,
    has_email: intent?.has_email === true,
    mobile_only: intent?.mobile_only === true,
    has_social: intent?.has_social === true,
  };
  for (const [name, wanted] of Object.entries(wants)) {
    if (wanted && !fields[name].checked) { fields[name].checked = true; fromWords.add(name); }
    if (!wanted && fromWords.delete(name)) fields[name].checked = false;
  }
  const website = intent?.has_website == null ? null : intent.has_website ? 'yes' : 'no';
  if (website) { fields.website.value = website; fromWords.add('website'); }
  else if (fromWords.delete('website')) fields.website.value = 'any';
  if (intent?.sort) { fields.sort.value = intent.sort; fromWords.add('sort'); }
  else if (fromWords.delete('sort')) fields.sort.value = 'priority';
  const limits = {
    min_rating: intent?.min_rating == null ? '' : String(intent.min_rating),
    min_reviews: intent?.min_reviews == null ? '' : String(intent.min_reviews),
  };
  for (const [name, value] of Object.entries(limits)) {
    if (value) { choose(name, value); fromWords.add(name); }
    else if (fromWords.delete(name)) fields[name].value = '';
  }
  if (intent?.exclude.length) { fields.exclude.value = intent.exclude.join(', '); fromWords.add('exclude'); }
  else if (fromWords.delete('exclude')) fields.exclude.value = '';
}

function locate() {
  if (here || locating || !navigator.geolocation) return locating;
  locating = new Promise(resolve => navigator.geolocation.getCurrentPosition(
    pos => { here = { lat: pos.coords.latitude, lng: pos.coords.longitude }; resolve(); },
    () => resolve(),
    { maximumAge: 600000, timeout: 10000 },
  )).finally(() => { locating = null; });
  return locating;
}

function showReading() {
  const box = $('reading');
  const parts = intent?.understood ?? [];
  if (!parts.length && !intent?.ignored.length) { box.replaceChildren(); return; }
  const chips = parts.map(u => {
    const chip = el('span', null, 'chip ' + u.part);
    chip.append(el('small', PART_NAMES[u.part] ?? u.part), el('b', u.label));
    chip.title = `From “${u.typed}”`;
    return chip;
  });
  const nodes = [el('span', 'Understood as', 'lead-in'), ...chips];
  if (intent.ignored.length) nodes.push(el('span', `Not used: ${intent.ignored.join(', ')}`, 'note'));
  if (fields.sort.value === 'distance' && !intent.areas.length && !here) {
    nodes.push(el('span', navigator.geolocation
      ? 'Allow location access, or name an area, to sort by distance.'
      : 'Name an area to sort by distance.', 'note'));
  }
  box.replaceChildren(...nodes);
}

function contactLine(cls, href, value, note) {
  const line = el('div', null, 'line ' + cls);
  const a = el('a', value);
  a.href = href;
  const copy = button('Copy', async () => {
    try {
      await navigator.clipboard.writeText(value);
      copy.textContent = 'Copied';
    } catch {
      copy.textContent = 'Copy failed';
    }
    setTimeout(() => { copy.textContent = 'Copy'; }, 1500);
  }, 'copy');
  copy.setAttribute('aria-label', 'Copy ' + value);
  line.append(a);
  if (note) line.append(el('small', note));
  line.append(copy);
  return line;
}

function distanceNote(value) {
  if (value == null) return null;
  const area = intent?.understood.find(u => u.part === 'area');
  return area ? `${km(value)} from ${area.label} centre` : `${km(value)} away`;
}

const items = new Map();   // lead key -> its list item

function sourceLabel(l) {
  if (l.source === 'overture') return 'Overture';
  if (l.source === 'osm') return 'OpenStreetMap';
  const extra = [l.also_in_overture && 'Overture', l.also_in_osm && 'OpenStreetMap'].filter(Boolean);
  return ['Google', ...extra].join(' + ');
}

function item(l) {
  const li = el('li', null, 'lead');
  li.tabIndex = 0;
  const google = l.source === 'google';
  const score = google ? (l.score ?? '–') : (l.confidence == null ? '–' : Math.round(l.confidence * 100));
  const badge = el('b', score, 'score');
  badge.title = [google ? 'Prospect score from Google Maps data, out of 100'
    : 'How sure the open dataset is that this record is right (%)', ...l.score_reasons].join('\n');
  const body = el('div', null, 'body');
  const top = el('div', null, 'top');
  top.append(el('h2', l.name), el('span', l.distance_km == null ? '' : km(l.distance_km), 'dist'));
  const meta = el('div', null, 'meta');
  for (const part of [l.category, l.rating && `★ ${l.rating} (${l.review_count ?? '?'})`,
    sourceLabel(l)]) {
    if (part) meta.append(el('span', part));
  }
  body.append(top, meta);
  if (l.phone) body.append(contactLine('phone', 'tel:' + l.phone.replace(/[^+0-9]/g, ''), l.phone));
  else body.append(el('div', 'No phone listed', 'none'));
  li.append(badge, body);
  li.dataset.key = l.key;
  items.set(l.key, li);
  const choose = e => { if (!e.target.closest('a, button')) select(l.key, { center: true }); };
  li.addEventListener('click', choose);
  li.addEventListener('keydown', e => { if (e.key === 'Enter' && e.target === li) select(l.key, { center: true }); });
  return li;
}

function narrowed() {
  return only || CHECKS.some(n => fields[n].checked) ||
    Object.entries(CHOICES).some(([name, unset]) => fields[name].value.trim() !== unset);
}

function emptyState() {
  const box = el('li', null, 'empty');
  const areas = intent?.areas.length;
  box.append(el('p', narrowed()
    ? 'No leads match with these options on.'
    : areas ? 'No leads match in this area. Try a nearby area or a simpler kind of business.'
      : 'No leads match. Try a simpler word such as "restaurant".'));
  if (fields.min_rating.value || fields.min_reviews.value) {
    box.append(el('p', 'Ratings and review counts come only from Google Maps leads. Overture and OpenStreetMap ' +
      'leads have none, so a rating or review limit hides them.', 'hint'));
  }
  if (narrowed()) {
    box.append(button('Turn the options off', () => {
      for (const name of CHECKS) fields[name].checked = false;
      for (const [name, unset] of Object.entries(CHOICES)) fields[name].value = unset;
      fromWords.clear();
      only = '';
      reload();
    }));
  }
  return box;
}

function showFacets(categories, total) {
  // A chosen category stays visible, so it can be switched off, even when it leaves the top list.
  if (only && !categories.some(c => c.name === only)) categories = [{ name: only, count: total }, ...categories];
  const chips = categories.map(({ name, count }) => {
    const chip = button(name, () => { only = only === name ? '' : name; reload(); });
    chip.append(el('small', count.toLocaleString()));
    chip.setAttribute('aria-pressed', String(only === name));
    return chip;
  });
  $('facets').replaceChildren(...chips);
  updateTabs();
  if (only) $('facets').querySelector('[aria-pressed="true"]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
}

// The category tabs scroll sideways; arrows show only while there is more in that direction.
function updateTabs() {
  const t = $('facets');
  $('tprev').hidden = t.scrollLeft <= 1;
  $('tnext').hidden = t.scrollLeft >= t.scrollWidth - t.clientWidth - 1;
}
$('facets').addEventListener('scroll', updateTabs, { passive: true });
$('facets').addEventListener('wheel', e => {
  const t = $('facets');
  if (t.scrollWidth <= t.clientWidth || Math.abs(e.deltaY) <= Math.abs(e.deltaX)) return;
  e.preventDefault();
  t.scrollLeft += e.deltaY;
}, { passive: false });
$('tprev').onclick = () => $('facets').scrollBy({ left: -$('facets').clientWidth * 0.7, behavior: 'smooth' });
$('tnext').onclick = () => $('facets').scrollBy({ left: $('facets').clientWidth * 0.7, behavior: 'smooth' });
new ResizeObserver(updateTabs).observe($('facets'));

function showSummary(data) {
  $('csv').title = `Download all ${data.total.toLocaleString()} matching leads as CSV`;
  const what = intent?.understood.filter(u => u.part === 'kind' || u.part === 'name').map(u => u.label).join(', ');
  const where = intent?.understood.filter(u => u.part === 'area').map(u => u.label).join(' or ');
  $('summary').replaceChildren(el('b', data.total.toLocaleString()), ' ' + (data.total === 1 ? 'lead' : 'leads') +
    (what ? ` for ${what}` : '') + (only ? ` in ${only}` : '') + (where ? ` in ${where}` : '') +
    `, ${data.with_phone.toLocaleString()} with a phone, ${data.with_email.toLocaleString()} with an email`);
}

// One run: read the typed line (when it changed), then fetch the leads. A newer run cancels it.
async function go({ reread }) {
  run?.abort();
  const mine = run = new AbortController();
  $('list').classList.add('loading');
  $('prev').disabled = $('next').disabled = true;
  try {
    if (reread) {
      const q = fields.q.value.trim();
      intent = null;
      if (q) {
        const response = await fetch('/understand?' + new URLSearchParams({ q }), { signal: mine.signal });
        if (!response.ok) throw new Error(response.statusText);
        intent = await response.json();
      }
      applyIntent();
    }
    if (fields.sort.value === 'distance' && !intent?.areas.length) await locate();
    if (mine !== run) return;
    showReading();
    await load(mine.signal);
  } catch (e) {
    if (e.name === 'AbortError') return;
    $('error').textContent = `Could not load leads (${e.message}). Check that the database is running, then press Search.`;
  }
  if (mine === run) $('list').classList.remove('loading');
}

async function load(signal) {
  const p = filters();
  history.replaceState(null, '', '?' + p);
  updateFilterCount();
  const q = boardQuery(p);
  $('csv').href = '/leads.csv?' + q;
  const kind = intent?.understood.find(u => u.part === 'kind')?.label.toLowerCase();
  for (const chip of $('picks').children) chip.setAttribute('aria-pressed', String(chip.textContent.toLowerCase() === kind));
  q.set('offset', offset); q.set('limit', SIZE);
  const response = await fetch('/data?' + q, { signal });
  if (!response.ok) throw new Error(response.statusText);
  const data = await response.json();
  showSummary(data);
  showFacets(data.categories, data.total);
  items.clear();
  $('list').replaceChildren(...(data.rows.length ? data.rows.map(item) : [emptyState()]));
  showMap(data.rows);
  $('range').textContent = `${offset + 1}–${offset + data.rows.length} of ${data.total.toLocaleString()}`;
  $('prev').disabled = offset === 0;
  $('next').disabled = offset + SIZE >= data.total;
  $('pager').hidden = data.total <= SIZE;
  $('error').textContent = '';
}

function search() {
  clearTimeout(timer);
  offset = 0;
  go({ reread: true });
}

function reload() {
  clearTimeout(timer);
  offset = 0;
  go({ reread: false });
}

// A kind picked from the list keeps the areas and wishes already typed.
function pick(kind) {
  const kept = (intent?.understood ?? []).filter(u => u.part !== 'kind' && u.part !== 'name').map(u => u.typed);
  const current = intent?.understood.find(u => u.part === 'kind')?.label.toLowerCase();
  fields.q.value = (current === kind.toLowerCase() ? kept : [kind, ...kept]).join(' ');
  only = '';
  search();
}

// The Filters panel and its badge.
const fpanel = $('fpanel'), fbtn = $('fbtn');
function setPanel(open) { fpanel.hidden = !open; fbtn.setAttribute('aria-expanded', String(open)); }
function updateFilterCount() {
  let n = CHECKS.filter(name => fields[name].checked).length;
  n += Object.entries(CHOICES).filter(([name, unset]) => fields[name].value.trim() !== unset).length;
  if (fields.source.value !== 'all') n++;
  if (fields.sort.value !== 'priority') n++;
  if (only) n++;
  updateContact();
  $('fcount').textContent = n;
  $('fcount').hidden = n === 0;
}
// Contact: one choice that drives the has_phone and has_email options.
function updateContact() {
  const c = fields.has_phone.checked && fields.has_email.checked ? 'both' : fields.has_phone.checked ? 'phone'
    : fields.has_email.checked ? 'email' : 'any';
  for (const b of document.querySelectorAll('.seg button')) b.setAttribute('aria-checked', String(b.dataset.c === c));
}
document.querySelector('.seg').addEventListener('click', e => {
  const c = e.target.closest('button')?.dataset.c;
  if (!c) return;
  fields.has_phone.checked = c === 'phone' || c === 'both';
  fields.has_email.checked = c === 'email' || c === 'both';
  fromWords.delete('has_phone'); fromWords.delete('has_email');
  reload();
});
fbtn.onclick = () => setPanel(fpanel.hidden);
document.addEventListener('click', e => {
  if (!e.target.closest('#fpanel, #fbtn') || e.target.closest('#fpanel .picks button, #fpanel .examples button')) setPanel(false);
});
document.addEventListener('keydown', e => { if (e.key === 'Escape') setPanel(false); });

form.addEventListener('submit', e => { e.preventDefault(); setPanel(false); closeHints(); search(); });
form.addEventListener('input', e => {
  if (e.target.name === 'q') {
    only = '';
    clearTimeout(timer);
    timer = setTimeout(search, TYPING_MS);
    clearTimeout(hintTimer);
    hintTimer = setTimeout(loadHints, SUGGEST_MS);
    return;
  }
  fromWords.delete(e.target.name);   // set by hand now; the words no longer own it
  if (e.target.name === 'exclude') {
    clearTimeout(timer);
    timer = setTimeout(reload, TYPING_MS);
    return;
  }
  reload();
});

// ---- Suggestions while typing: finish an area or a kind of business.
async function loadHints() {
  const q = fields.q.value;
  if (!q.trim() || /\s$/.test(q) || document.activeElement !== fields.q) { closeHints(); return; }
  hintRun?.abort();
  const mine = hintRun = new AbortController();
  try {
    const response = await fetch('/suggest?' + new URLSearchParams({ q }), { signal: mine.signal });
    if (!response.ok) return;
    const list = await response.json();
    if (mine === hintRun && fields.q.value === q) showHints(list);
  } catch { /* a newer key press, or the server is gone: no suggestions */ }
}

function showHints(list) {
  hints = list;
  hintAt = -1;
  const box = $('suggest');
  box.replaceChildren(...list.map((h, i) => {
    const li = el('li');
    li.id = 'hint' + i;
    li.setAttribute('role', 'option');
    li.setAttribute('aria-selected', 'false');
    li.append(el('span', h.label), el('small', h.kind === 'area' ? 'Area' : 'Kind'));
    li.addEventListener('mousedown', e => { e.preventDefault(); useHint(i); });
    return li;
  }));
  box.hidden = !list.length;
  fields.q.setAttribute('aria-expanded', String(list.length > 0));
}

function closeHints() {
  hintRun?.abort();
  clearTimeout(hintTimer);
  showHints([]);
  fields.q.removeAttribute('aria-activedescendant');
}

function markHint(i) {
  hintAt = i;
  for (const li of $('suggest').children) li.setAttribute('aria-selected', String(li.id === 'hint' + i));
  if (i >= 0) fields.q.setAttribute('aria-activedescendant', 'hint' + i);
  else fields.q.removeAttribute('aria-activedescendant');
}

function useHint(i) {
  fields.q.value = hints[i].line;
  closeHints();
  fields.q.focus();
  search();
}

fields.q.addEventListener('keydown', e => {
  if (!hints.length) return;
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    e.preventDefault();
    // Positions cycle through the suggestions and back to the typed line (-1).
    const step = e.key === 'ArrowDown' ? 1 : -1, n = hints.length + 1;
    markHint((hintAt + 1 + step + n) % n - 1);
  } else if ((e.key === 'Enter' || e.key === 'Tab') && hintAt >= 0) {
    e.preventDefault();
    useHint(hintAt);
  } else if (e.key === 'Escape') {
    e.stopPropagation();
    closeHints();
  }
});
fields.q.addEventListener('blur', () => setTimeout(closeHints, 0));

// ---- Saved searches, kept in this browser only.
function savedList() {
  try {
    const list = JSON.parse(localStorage.getItem(SAVED_KEY) || '[]');
    return Array.isArray(list) ? list.filter(s => typeof s?.name === 'string' && typeof s?.params === 'string') : [];
  } catch { return []; }
}

function storeSaved(list) {
  try { localStorage.setItem(SAVED_KEY, JSON.stringify(list.slice(0, SAVED_MAX))); } catch { /* private mode */ }
  showSaved();
}

function saveSearch() {
  const params = filters().toString();
  const name = (fields.q.value.trim() || 'All leads') + (only ? ` · ${only}` : '');
  storeSaved([{ name, params }, ...savedList().filter(s => s.params !== params)]);
  $('savebtn').textContent = 'Saved';
  setTimeout(() => { $('savebtn').textContent = 'Save this search'; }, 1500);
}

function openSaved(s) {
  history.replaceState(null, '', '?' + new URLSearchParams(s.params));
  fromWords.clear();
  restore();
  setPanel(false);
  search();
}

function showSaved() {
  const list = savedList();
  const nodes = list.map(s => {
    const item = el('div', null, 'item');
    const open = button(s.name, () => openSaved(s), 'sname');
    open.title = 'Open this search';
    const remove = button('×', e => {
      e.stopPropagation();   // the item is gone from the page before the panel sees the click
      storeSaved(savedList().filter(x => x.params !== s.params));
    }, 'sdel');
    remove.setAttribute('aria-label', 'Delete the saved search ' + s.name);
    item.append(open, remove);
    return item;
  });
  if (!list.length) nodes.push(el('p', 'Nothing saved yet. Save a search to come back to it in one click.', 'note'));
  $('saved').replaceChildren(...nodes);
}
$('savebtn').onclick = saveSearch;
showSaved();
$('picks').append(...PICKS.map(name => button(name, () => pick(name))));
$('examples').append(...EXAMPLES.map(text => button(text, () => { fields.q.value = text; search(); })));
$('prev').onclick = () => { offset = Math.max(0, offset - SIZE); go({ reread: false }); $('side').scrollTop = 0; };
$('next').onclick = () => { offset += SIZE; go({ reread: false }); $('side').scrollTop = 0; };

// ---- Map: OpenStreetMap tiles drawn under the leads. Only tile images are fetched from outside.
const NS = 'http://www.w3.org/2000/svg';
const TILE = 256;
const SOURCES = {
  map: { max: 19, layers: [(z, x, y) => `https://tile.openstreetmap.org/${z}/${x}/${y}.png`],
    credit: ['© ', ['OpenStreetMap', 'https://www.openstreetmap.org/copyright'], ' contributors'] },
  satellite: { max: 19, layers: [
    (z, x, y) => `https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/${z}/${y}/${x}`,
    (z, x, y) => `https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/${z}/${y}/${x}`],
    credit: ['Imagery © ', ['Esri', 'https://www.esri.com'], ', Maxar, Earthstar Geographics'] },
  terrain: { max: 17, layers: [(z, x, y) => `https://tile.opentopomap.org/${z}/${x}/${y}.png`],
    credit: ['© ', ['OpenTopoMap', 'https://opentopomap.org'], ' (CC-BY-SA), © OpenStreetMap contributors'] },
};
const view = { w: 600, h: 400, z: 12, cx: 0.5, cy: 0.5, pts: [], sel: '', rows: new Map(), dragged: false, type: 'map' };

function svg(tag, attrs, parent) {
  const n = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) n.setAttribute(k, v);
  if (parent) parent.append(n);
  return n;
}

// Web Mercator, as world coordinates from 0 to 1.
const worldX = lng => (lng + 180) / 360;
const worldY = lat => 0.5 - Math.log(Math.tan(Math.PI / 4 + lat * Math.PI / 360)) / (2 * Math.PI);
const pxPerWorld = () => TILE * 2 ** view.z;
const clampZ = z => Math.min(19, Math.max(2, z));

function fitMap() {
  if (!view.pts.length) { view.cx = worldX(90.4); view.cy = worldY(23.8); view.z = 11; drawMap(); return; }
  const xs = view.pts.map(p => p.x), ys = view.pts.map(p => p.y);
  const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  view.cx = (x0 + x1) / 2; view.cy = (y0 + y1) / 2;
  const dx = Math.max(x1 - x0, 1e-6) * 1.3, dy = Math.max(y1 - y0, 1e-6) * 1.3;
  view.z = clampZ(Math.min(Math.log2(view.w / (TILE * dx)), Math.log2(view.h / (TILE * dy)), 17));
  drawMap();
}

function showMap(rows) {
  const located = rows.filter(l => l.location);
  view.rows = new Map(rows.map(l => [l.key, l]));
  view.sel = view.rows.has(view.sel) ? view.sel : '';
  view.pts = located.map(l => ({ l, x: worldX(l.location.lng), y: worldY(l.location.lat) }));
  $('maphint').textContent = rows.length
    ? `${located.length} of ${rows.length} leads on this page have a position`
    : '';
  fitMap();
  renderDetail();
}

function drawMap() {
  const s = $('map');
  s.setAttribute('viewBox', `0 0 ${view.w} ${view.h}`);
  s.replaceChildren();
  const k = pxPerWorld();
  const sx = x => (x - view.cx) * k + view.w / 2, sy = y => (y - view.cy) * k + view.h / 2;
  const src = SOURCES[view.type];
  const tz = Math.min(Math.round(view.z), src.max), n = 2 ** tz, size = k / n;
  const tiles = svg('g', { class: 'tiles' }, s);
  const x0 = Math.floor((view.cx - view.w / 2 / k) * n), x1 = Math.floor((view.cx + view.w / 2 / k) * n);
  const y0 = Math.max(0, Math.floor((view.cy - view.h / 2 / k) * n)), y1 = Math.min(n - 1, Math.floor((view.cy + view.h / 2 / k) * n));
  if ((x1 - x0 + 1) * (y1 - y0 + 1) <= 80) {
    for (const layer of src.layers) {
      for (let ty = y0; ty <= y1; ty++) {
        for (let tx = x0; tx <= x1; tx++) {
          svg('image', { href: layer(tz, ((tx % n) + n) % n, ty), x: sx(tx / n) - .5, y: sy(ty / n) - .5,
            width: size + 1, height: size + 1, preserveAspectRatio: 'none' }, tiles);
        }
      }
    }
  }
  // Scale bar: metres per screen pixel at this latitude.
  const lat = 360 / Math.PI * Math.atan(Math.exp(Math.PI * (1 - 2 * view.cy))) - 90;
  const perPx = 40075016.686 * Math.cos(lat * Math.PI / 180) / k;
  const step = [10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000, 100000].find(v => v / perPx >= 70) ?? 100000;
  const bar = svg('g', { class: 'scale', transform: `translate(14 ${view.h - 26})` }, s);
  svg('rect', { x: -6, y: -20, width: step / perPx + 12, height: 30, class: 'scalebg' }, bar);
  svg('line', { x1: 0, x2: step / perPx, y1: 0, y2: 0 }, bar);
  svg('text', { x: 0, y: -6 }, bar).textContent = step < 1000 ? `${step} m` : `${step / 1000} km`;
  const dots = [...view.pts].sort((a, b) => (a.l.key === view.sel) - (b.l.key === view.sel));
  let pinned = null;
  for (const p of dots) {
    const on = p.l.key === view.sel, cx = sx(p.x), cy = sy(p.y);
    if (cx < -30 || cx > view.w + 30 || cy < -50 || cy > view.h + 30) continue;
    if (on) { pinned = { p, cx, cy }; continue; }
    const dot = svg('circle', { cx, cy, r: 7, class: 'dot' }, s);
    svg('title', {}, dot).textContent = p.l.name;
    dot.addEventListener('click', () => { if (!view.dragged) select(p.l.key, { scroll: true }); });
  }
  if (pinned) drawPin(s, pinned.p.l.name, pinned.cx, pinned.cy);
  view.pop = false;
}

// The selected lead: a colourful map pin whose tip sits on the exact spot.
function drawPin(s, name, cx, cy) {
  const defs = svg('defs', {}, s);
  const across = svg('linearGradient', { id: 'pinAcross', x1: 0, y1: 0, x2: 1, y2: 0 }, defs);
  for (const [o, c] of [[0, '#ea4335'], [0.3, '#c9506f'], [0.5, '#4285f4'], [0.75, '#3b8fd0'], [1, '#34a853']]) {
    svg('stop', { offset: o, 'stop-color': c }, across);
  }
  const down = svg('linearGradient', { id: 'pinDown', x1: 0, y1: 0, x2: 0, y2: 1 }, defs);
  svg('stop', { offset: 0.42, 'stop-color': '#34a853', 'stop-opacity': 0 }, down);
  svg('stop', { offset: 0.72, 'stop-color': '#34a853', 'stop-opacity': 1 }, down);
  const warm = svg('radialGradient', { id: 'pinWarm', cx: 0.2, cy: 0.62, r: 0.45 }, defs);
  svg('stop', { offset: 0, 'stop-color': '#fbbc05', 'stop-opacity': 1 }, warm);
  svg('stop', { offset: 1, 'stop-color': '#fbbc05', 'stop-opacity': 0 }, warm);
  const clip = svg('clipPath', { id: 'pinShape' }, defs);
  const shape = 'M14 0C6.3 0 0 6.1 0 13.7c0 5 3 9.4 7 13.9 2.5 2.8 5 5.4 6.2 8 .4.7 1.2.7 1.6 0 1.2-2.6 3.7-5.2 6.2-8 4-4.5 7-8.9 7-13.9C28 6.1 21.7 0 14 0Z';
  svg('path', { d: shape }, clip);
  svg('ellipse', { cx, cy, rx: 9, ry: 3.5, class: 'pinshadow' }, s);
  const scale = 1.7;
  const at = svg('g', { transform: `translate(${cx - 14 * scale} ${cy - 36 * scale}) scale(${scale})` }, s);
  const pin = svg('g', { class: view.pop ? 'pin pop' : 'pin' }, at);
  svg('title', {}, pin).textContent = name;
  const body = svg('g', { 'clip-path': 'url(#pinShape)' }, pin);
  svg('rect', { width: 28, height: 36, fill: 'url(#pinAcross)' }, body);
  svg('rect', { width: 28, height: 36, fill: 'url(#pinWarm)' }, body);
  svg('rect', { width: 28, height: 36, fill: 'url(#pinDown)' }, body);
  svg('circle', { cx: 14, cy: 13.7, r: 5.6, fill: '#fff' }, pin);
  svg('text', { x: cx + 26, y: cy - 26, class: 'label' }, s).textContent = name;
}

function setType(type) {
  view.type = SOURCES[type] ? type : 'map';
  try { localStorage.setItem('mapType', view.type); } catch { /* private mode */ }
  for (const b of $('lmenu').children) b.setAttribute('aria-checked', String(b.dataset.type === view.type));
  const nodes = SOURCES[view.type].credit.map(p => {
    if (typeof p === 'string') return p;
    const a = el('a', p[0]);
    a.href = p[1]; a.target = '_blank'; a.rel = 'noopener noreferrer';
    return a;
  });
  $('credit').replaceChildren(...nodes);
  $('map').classList.toggle('dark', view.type === 'satellite');
  drawMap();
}

function select(key, { center = false, scroll = false } = {}) {
  view.sel = key;
  view.pop = true;
  for (const [k, li] of items) li.classList.toggle('sel', k === key);
  const p = view.pts.find(q => q.l.key === key);
  if (center && p) {
    view.z = Math.max(view.z, 15);
    view.cx = p.x; view.cy = p.y;
    // On phones the detail card covers the lower part of the map, so keep the pin in the upper part.
    if (matchMedia('(max-width: 860px)').matches) view.cy += view.h * 0.2 / pxPerWorld();
  }
  if (scroll) items.get(key)?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  drawMap();
  renderDetail();
}

function renderDetail() {
  const box = $('detail');
  const l = view.rows.get(view.sel);
  if (!l) { box.hidden = true; box.replaceChildren(); return; }
  box.hidden = false;
  const head = el('div', null, 'dhead');
  head.append(el('h3', l.name), button('×', () => select(''), 'dclose'));
  head.lastChild.setAttribute('aria-label', 'Close details');
  const sub = el('p', [l.category, l.rating && `★ ${l.rating} (${l.review_count ?? '?'} reviews)`].filter(Boolean).join(' · '), 'dsub');
  const nodes = [head, sub];
  if (l.address) nodes.push(el('p', l.address, 'daddr'));
  if (l.phone) {
    const call = el('a', 'Call ' + l.phone, 'call');
    call.href = 'tel:' + l.phone.replace(/[^+0-9]/g, '');
    nodes.push(call, contactLine('phone', call.href, l.phone));
    nodes.at(-1).firstChild.hidden = true;
  }
  if (l.email) nodes.push(contactLine('email', 'mailto:' + encodeURIComponent(l.email).replace('%40', '@'), l.email));
  const links = el('div', null, 'links');
  link(links, l.website_url, 'Website');
  link(links, l.social_url, 'Social page');
  link(links, l.map_url || 'https://www.google.com/maps/search/?api=1&query=' +
    encodeURIComponent([l.name, l.address].filter(Boolean).join(' ')), 'Open in Google Maps');
  nodes.push(links);
  if (l.score_reasons.length) {
    const d = el('details');
    d.append(el('summary', 'Why this score'), ...l.score_reasons.map(r => el('div', r)));
    nodes.push(d);
  }
  box.replaceChildren(...nodes);
}

function zoom(dz, ax = view.w / 2, ay = view.h / 2) {
  const before = pxPerWorld();
  const wx = view.cx + (ax - view.w / 2) / before, wy = view.cy + (ay - view.h / 2) / before;
  view.z = clampZ(view.z + dz);
  const after = pxPerWorld();
  view.cx = wx - (ax - view.w / 2) / after; view.cy = wy - (ay - view.h / 2) / after;
  drawMap();
}

(function wireMap() {
  const s = $('map');
  new ResizeObserver(() => {
    const r = s.getBoundingClientRect();
    if (r.width && (Math.abs(r.width - view.w) > 1 || Math.abs(r.height - view.h) > 1)) {
      view.w = r.width; view.h = r.height; fitMap();
    }
  }).observe(s);
  let drag = null;
  s.addEventListener('pointerdown', e => { drag = { x: e.clientX, y: e.clientY }; view.dragged = false; });
  s.addEventListener('pointermove', e => {
    if (!drag) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    if (!view.dragged && Math.hypot(dx, dy) < 4) return;
    view.dragged = true;
    view.cx -= dx / pxPerWorld(); view.cy -= dy / pxPerWorld();
    drag = { x: e.clientX, y: e.clientY };
    drawMap();
  });
  const end = () => { drag = null; setTimeout(() => { view.dragged = false; }, 0); };
  s.addEventListener('pointerup', end);
  s.addEventListener('pointerleave', end);
  s.addEventListener('wheel', e => {
    e.preventDefault();
    const r = s.getBoundingClientRect();
    zoom(e.deltaY < 0 ? 0.5 : -0.5, e.clientX - r.left, e.clientY - r.top);
  }, { passive: false });
  const menu = $('lmenu'), toggle = $('lbtn');
  const setOpen = open => { menu.hidden = !open; toggle.setAttribute('aria-expanded', String(open)); };
  toggle.onclick = () => setOpen(menu.hidden);
  menu.onclick = e => { const b = e.target.closest('button'); if (b) { setType(b.dataset.type); setOpen(false); } };
  document.addEventListener('click', e => { if (!e.target.closest('.layers')) setOpen(false); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape') setOpen(false); });
  let saved = 'map';
  try { saved = localStorage.getItem('mapType') || 'map'; } catch { /* private mode */ }
  setType(saved);
  $('zin').onclick = () => zoom(1);
  $('zout').onclick = () => zoom(-1);
  $('zfit').onclick = fitMap;
})();
restore();
search();
