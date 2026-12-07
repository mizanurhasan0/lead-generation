"""In-page JavaScript snippets, as constants (02-maps.md sections 4.3, 4.4, 4.5, 7).

Each is a function expression for ``MapsPage.evaluate``. They read the page and scroll the
result feed; none of them changes ``navigator`` or any browser identity. Selectors use only
``role``, ``href`` and element types, never obfuscated class names.
"""

STATE_READER = """
(whole) => {
  const state = window.APP_INITIALIZATION_STATE;
  if (state === undefined || state === null) return null;
  const prefixed = [];
  const visit = (node, depth) => {
    if (depth > 6 || node === null || node === undefined) return;
    if (typeof node === "string") {
      if (node.length > 1000 && node.startsWith(")]}'")) prefixed.push(node);
      return;
    }
    if (typeof node !== "object") return;
    for (const key of Object.keys(node)) visit(node[key], depth + 1);
  };
  visit(state, 0);
  if (prefixed.length === 0) return null;
  const longest = prefixed.reduce((a, b) => (b.length > a.length ? b : a));
  if (!whole) return longest;
  try {
    return JSON.stringify(state);
  } catch (err) {
    return longest;
  }
}
"""
"""02 §4.5: ``null`` until the state holds an embedded prefixed payload. With ``whole`` the whole
state (place pages: the parser picks ``root[3][6]`` / ``root[3][5]``), else the longest embedded
payload, which is what ``parse_search`` would pick anyway (S2) and which keeps an empty search's
large state from tripping the parser's "large payload without records" rule."""

FEED_METRICS = """
(scroll) => {
  const feed = document.querySelector('div[role="feed"]');
  if (feed === null) {
    return {feed: false, height: 0, cards: 0, end_marker: false, url: location.href};
  }
  if (scroll) feed.scrollTop = feed.scrollHeight;
  const cards = feed.querySelectorAll('a[href*="/maps/place/"]').length;
  const tail = Array.from(feed.children).slice(-2).map((el) => el.textContent || "").join(" ");
  return {
    feed: true,
    height: feed.scrollHeight,
    cards: cards,
    end_marker: tail.toLowerCase().includes("reached the end"),
    url: location.href,
  };
}
"""
"""02 §4.3: one call per iteration (``scroll=true``) or a read-only probe (``scroll=false``)."""

LINK_HARVEST = """
() => {
  const feed = document.querySelector('div[role="feed"]');
  if (feed === null) return [];
  const seen = new Set();
  const out = [];
  for (const a of feed.querySelectorAll('a[href*="/maps/place/"]')) {
    if (!seen.has(a.href)) { seen.add(a.href); out.push(a.href); }
  }
  return out;
}
"""
"""02 §4.4 branch D: place links of the feed in DOM order, de-duplicated."""

CONSENT_CONTROLS = 'button, [role="button"], input[type="submit"]'

CONSENT_PROBE = """
(selector) => {
  const forms = Array.from(document.querySelectorAll("form"));
  const consentForm = forms.some(
    (f) => (f.getAttribute("action") || "").includes("consent.google"));
  const controls = Array.from(document.querySelectorAll(selector)).map((el, index) => {
    const form = el.closest("form");
    const text = String(el.innerText || el.value || el.getAttribute("aria-label") || "");
    return {
      index: index,
      text: text.slice(0, 200),
      form_action: form === null ? "" : (form.getAttribute("action") || "").slice(0, 300),
      form_index: form === null ? -1 : forms.indexOf(form),
      hidden: form === null ? [] : Array.from(form.querySelectorAll('input[type="hidden"]'))
        .slice(0, 20).map((i) => [String(i.name).slice(0, 40), String(i.value).slice(0, 40)]),
    };
  });
  return {url: location.href, consent_form: consentForm, controls: controls.slice(0, 200)};
}
"""
"""02 §7: the consent form (language-free) and every clickable control in DOM order."""

CONSENT_CLICK = """
([selector, index, expectedText]) => {
  const el = document.querySelectorAll(selector)[index];
  if (el === undefined) return false;
  const text = String(el.innerText || el.value || el.getAttribute("aria-label") || "")
    .slice(0, 200);
  // The page may have re-rendered since the probe, and the control at this index may now be
  // "accept": click only if it still carries the very label that was judged a reject label.
  if (text !== expectedText) return false;
  el.click();
  return true;
}
"""
"""02 §7: click exactly one control, chosen in Python from ``CONSENT_PROBE``, and only while it
still shows the label that choice was based on."""

IN_PAGE_FETCH = """
async ([url, timeoutMs, maxChars]) => {
  const controller = new AbortController();
  // Kept where IN_PAGE_ABORT finds it: should Python give up on this evaluate, the fetch
  // keeps running until the next call stops it.
  window.__leadatlasAbort = controller;
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(url, {credentials: "include", signal: controller.signal});
    const body = await response.text();
    return {
      ok: true,
      status: response.status,
      url: response.url,
      content_type: response.headers.get("content-type"),
      body: body.slice(0, maxChars),
    };
  } catch (err) {
    return {ok: false, timeout: controller.signal.aborted};
  } finally {
    clearTimeout(timer);
    if (window.__leadatlasAbort === controller) window.__leadatlasAbort = null;
  }
}
"""
"""02 §3.2 ``InPageTransport``: a same-origin ``fetch`` from a real Chrome page, aborted on time."""

IN_PAGE_ABORT = """
() => {
  const controller = window.__leadatlasAbort;
  window.__leadatlasAbort = null;
  if (controller === undefined || controller === null) return false;
  controller.abort();
  return true;
}
"""
"""Aborts the fetch ``IN_PAGE_FETCH`` left running when its ``evaluate`` call was given up."""

READ_USER_AGENT = "() => navigator.userAgent"
"""Read-only: the browser's own user agent (checked for ``HeadlessChrome``)."""
