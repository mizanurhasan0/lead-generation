// Every value from the data sources is untrusted: inserted with textContent, links checked.
'use strict';
const $ = id => document.getElementById(id);
const form = $('filters');
const fields = form.elements;
const SIZE = 50;
const DEFAULTS = { has_phone: true, no_website: false, has_email: false, reliable: true };
const PICKS = ['Restaurant', 'Software firm', 'Pharmacy', 'Clinic', 'School', 'Clothing', 'Beauty salon',
  'Hotel', 'Real estate', 'Furniture', 'Marketing', 'Travel'];
let offset = 0, only = '', request = null, timer = null;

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

// The filters live in the address bar, so a reload or a bookmark keeps the search.
function filters() {
  const p = new URLSearchParams({ source: fields.source.value, sort: fields.sort.value });
  for (const name of ['category', 'text']) if (fields[name].value.trim()) p.set(name, fields[name].value.trim());
  if (only) p.set('only', only);
  for (const name of ['has_phone', 'has_email', 'no_website']) if (fields[name].checked) p.set(name, 'true');
  if (fields.reliable.checked) p.set('min_confidence', '0.7');
  return p;
}

function restore() {
  const p = new URLSearchParams(location.search);
  const saved = p.has('source');
  for (const name of ['category', 'text']) fields[name].value = p.get(name) || '';
  fields.source.value = p.get('source') || 'all';
  fields.sort.value = p.get('sort') || 'priority';
  for (const name of ['has_phone', 'has_email', 'no_website']) {
    fields[name].checked = saved ? p.get(name) === 'true' : DEFAULTS[name];
  }
  fields.reliable.checked = saved ? p.has('min_confidence') : DEFAULTS.reliable;
  only = p.get('only') || '';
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

function emptyState() {
  const box = el('li', null, 'empty');
  const narrowed = only || ['has_phone', 'has_email', 'no_website', 'reliable'].some(n => fields[n].checked);
  box.append(el('p', narrowed
    ? 'No leads match with these filters on.'
    : 'No leads match. Try a simpler word such as "restaurant", or clear the area.'));
  if (narrowed) {
    box.append(button('Turn the filters off', () => {
      for (const name of ['has_phone', 'has_email', 'no_website', 'reliable']) fields[name].checked = false;
      only = '';
      search();
    }));
  }
  return box;
}

function showFacets(categories, total) {
  // A chosen category stays visible, so it can be switched off, even when it leaves the top list.
  if (only && !categories.some(c => c.name === only)) categories = [{ name: only, count: total }, ...categories];
  const chips = categories.map(({ name, count }) => {
    const chip = button(name, () => { only = only === name ? '' : name; search(); });
    chip.append(el('small', count.toLocaleString()));
    chip.setAttribute('aria-pressed', String(only === name));
    return chip;
  });
  $('facets').replaceChildren(...chips);
}

function showSummary(data) {
  const typed = fields.category.value.trim(), area = fields.text.value.trim();
  const p = $('summary');
  p.replaceChildren(el('b', data.total.toLocaleString()), ' ' + (data.total === 1 ? 'lead' : 'leads') +
    (typed ? ` for “${typed}”` : '') + (only ? ` in ${only}` : '') + (area ? ` matching “${area}”` : '') +
    `, ${data.with_phone.toLocaleString()} with a phone, ${data.with_email.toLocaleString()} with an email`);
}

async function load() {
  request?.abort();
  request = new AbortController();
  const p = filters();
  history.replaceState(null, '', '?' + p);
  $('csv').href = '/leads.csv?' + p;
  for (const chip of $('picks').children) {
    chip.setAttribute('aria-pressed', String(chip.textContent.toLowerCase() === fields.category.value.trim().toLowerCase()));
  }
  p.set('offset', offset); p.set('limit', SIZE);
  $('list').classList.add('loading');
  $('prev').disabled = $('next').disabled = true;
  try {
    const response = await fetch('/data?' + p, { signal: request.signal });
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
  } catch (e) {
    if (e.name === 'AbortError') return;
    $('error').textContent = `Could not load leads (${e.message}). Check that the database is running, then press Search.`;
  }
  $('list').classList.remove('loading');
}

function search() {
  clearTimeout(timer);
  offset = 0;
  load();
}

form.addEventListener('submit', e => { e.preventDefault(); search(); });
form.addEventListener('input', e => {
  if (e.target.name === 'category') only = '';
  clearTimeout(timer);
  const typing = e.target.name === 'category' || e.target.name === 'text';
  timer = setTimeout(search, typing ? 400 : 0);
});
$('picks').append(...PICKS.map(name => button(name, () => {
  fields.category.value = fields.category.value.trim().toLowerCase() === name.toLowerCase() ? '' : name;
  only = '';
  search();
})));
$('prev').onclick = () => { offset = Math.max(0, offset - SIZE); load(); scrollTo(0, 0); };
$('next').onclick = () => { offset += SIZE; load(); scrollTo(0, 0); };
fetch('/categories').then(r => r.json()).then(list => $('categories').replaceChildren(...list.map(name => {
  const option = el('option');
  option.value = name;
  return option;
}))).catch(() => {});
restore();
load();
