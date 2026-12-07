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
  'মিরপুর ১০ এ ফার্মেসি', 'best clinic in Dhanmondi with email'];
const PART_NAMES = { kind: 'Kind', name: 'Name', area: 'Area', website: 'Website', phone: 'Phone', email: 'Email', order: 'Order' };

// What the typed line asks for, from /understand. Options it switched on are remembered, so they
// switch off again when the words that asked for them are deleted; options set by hand stay.
let intent = null;
const fromWords = new Set();
let here = null;            // the browser's position, once the person allowed it
let locating = null;        // a pending position request
let offset = 0, only = '', run = null, timer = null;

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
  for (const name of ['has_phone', 'has_email']) if (fields[name].checked) p.set(name, 'true');
  if (fields.website.value !== 'any') p.set('website', fields.website.value);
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
  fields.website.value = p.get('website') || (p.get('no_website') === 'true' ? 'no' : 'any');
  fields.reliable.checked = saved ? p.has('min_confidence') : DEFAULTS.reliable;
  only = p.get('only') || '';
}

// Let the typed words set the options they mention, and undo what they no longer mention.
function applyIntent() {
  const wants = {
    has_phone: intent?.has_phone === true,
    has_email: intent?.has_email === true,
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

function card(l) {
  const box = el('li', null, 'lead'), rank = el('div', null, 'rank'), body = el('div'), contact = el('div', null, 'contact');
  if (l.source === 'google') {
    rank.append(el('b', l.score ?? '–'), el('span', 'score'));
    rank.title = 'Prospect score from Google Maps data, out of 100';
  } else {
    rank.append(el('b', l.confidence == null ? '–' : Math.round(l.confidence * 100)), el('span', 'trust %'));
    rank.title = 'How sure Overture is that this record is right';
  }
  const meta = el('div', null, 'meta');
  for (const part of [l.category, l.rating && `★ ${l.rating} (${l.review_count ?? '?'} reviews)`,
    l.source === 'overture' ? 'Overture' : l.also_in_overture ? 'Google and Overture' : 'Google Maps']) {
    if (part) meta.append(el('span', part));
  }
  const away = distanceNote(l.distance_km);
  if (away) meta.append(el('span', away, 'distance'));
  body.append(el('h2', l.name), meta);
  if (l.address) body.append(el('div', l.address, 'address'));
  const links = el('div', null, 'links');
  link(links, l.website_url, 'Website');
  link(links, l.social_url, 'Social page');
  link(links, l.map_url || 'https://www.google.com/maps/search/?api=1&query=' +
    encodeURIComponent([l.name, l.address].filter(Boolean).join(' ')), 'Map');
  body.append(links);
  if (l.score_reasons.length) {
    const details = el('details');
    details.append(el('summary', 'Why this score'), ...l.score_reasons.map(r => el('div', r)));
    body.append(details);
  }
  if (l.phone) {
    contact.append(contactLine('phone', 'tel:' + l.phone.replace(/[^+0-9]/g, ''), l.phone,
      l.phone_type && l.phone_type.replaceAll('_', ' ')));
  }
  if (l.email) {
    contact.append(contactLine('email', 'mailto:' + encodeURIComponent(l.email).replace('%40', '@'), l.email));
  }
  if (!l.phone && !l.email) contact.append(el('div', 'No phone or email listed', 'none'));
  box.append(rank, body, contact);
  return box;
}

function narrowed() {
  return only || ['has_phone', 'has_email', 'reliable'].some(n => fields[n].checked) || fields.website.value !== 'any';
}

function emptyState() {
  const box = el('li', null, 'empty');
  const areas = intent?.areas.length;
  box.append(el('p', narrowed()
    ? 'No leads match with these options on.'
    : areas ? 'No leads match in this area. Try a nearby area or a simpler kind of business.'
      : 'No leads match. Try a simpler word such as "restaurant".'));
  if (narrowed()) {
    box.append(button('Turn the options off', () => {
      for (const name of ['has_phone', 'has_email', 'reliable']) fields[name].checked = false;
      fields.website.value = 'any';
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
}

function showSummary(data) {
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
  $('list').replaceChildren(...(data.rows.length ? data.rows.map(card) : [emptyState()]));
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

form.addEventListener('submit', e => { e.preventDefault(); search(); });
form.addEventListener('input', e => {
  if (e.target.name === 'q') {
    only = '';
    clearTimeout(timer);
    timer = setTimeout(search, TYPING_MS);
    return;
  }
  for (const name of ['has_phone', 'has_email', 'website', 'sort']) if (e.target.name === name) fromWords.delete(name);
  reload();
});
$('picks').append(...PICKS.map(name => button(name, () => pick(name))));
$('examples').append(...EXAMPLES.map(text => button(text, () => { fields.q.value = text; search(); })));
$('prev').onclick = () => { offset = Math.max(0, offset - SIZE); go({ reread: false }); scrollTo(0, 0); };
$('next').onclick = () => { offset += SIZE; go({ reread: false }); scrollTo(0, 0); };
restore();
search();
