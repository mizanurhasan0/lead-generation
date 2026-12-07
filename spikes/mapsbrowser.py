"""Shared browser-capture helper used by s2_browser_capture.py and s3_headless_compare.py.

Opens one Maps search URL in the installed Google Chrome (Playwright
``channel="chrome"``, no UA or fingerprint changes), logs every request and
response, extracts the embedded state payload, scrolls the results feed, and
collects per-card DOM facts. One call = exactly one counted navigation.
"""
from __future__ import annotations

import json
import random
import re
import time
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlsplit

from playwright.sync_api import sync_playwright

from budget import Budget, looks_blocked
from scrub import collect_tokens, scrub, sha8

CAPTURES = Path(__file__).with_name("captures")
SEARCHES = {
    "austin": ("coffee shop", 30.2672, -97.7431),
    "dhaka": ("restaurant", 23.7806, 90.4074),
}
# Query parameters whose values look per-session; never written to disk.
SESSIONISH = {"psi", "ei", "ved", "ech", "gs_lcrp", "sxsrf", "biw", "bih", "opi", "lei"}


def search_url(city: str) -> str:
    q, lat, lng = SEARCHES[city]
    return f"https://www.google.com/maps/search/{quote(q)}/@{lat},{lng},14z?hl=en"


def short_url(url: str, redact: bool = True) -> str:
    """Truncate long query values (>200 chars) and redact session-ish ones."""
    parts = urlsplit(url)
    out = []
    for k, v in parse_qsl(parts.query, keep_blank_values=True):
        if redact and k in SESSIONISH:
            v = "<redacted>"
        elif len(v) > 200:
            v = v[:200] + f"...<+{len(v) - 200} chars>"
        out.append(f"{k}={v}")
    return f"{parts.scheme}://{parts.netloc}{parts.path}" + ("?" + "&".join(out) if out else "")


# JS: find the longest ")]}'"-prefixed string inside APP_INITIALIZATION_STATE.
FIND_STATE_JS = r"""
() => {
  const root = window.APP_INITIALIZATION_STATE;
  if (!root) return null;
  let best = null, bestPath = null, seen = new Set(), stack = [[root, []]], n = 0;
  while (stack.length && n < 300000) {
    const [node, path] = stack.pop(); n++;
    if (typeof node === 'string') {
      if (node.startsWith(")]}'") && (!best || node.length > best.length)) { best = node; bestPath = path; }
      continue;
    }
    if (node && typeof node === 'object' && !seen.has(node) && path.length < 25) {
      seen.add(node);
      for (const k of Object.keys(node)) stack.push([node[k], path.concat([k])]);
    }
  }
  return best ? {path: bestPath, payload: best, topLen: root.length} : {path: null, payload: null, topLen: root.length};
}
"""

# JS: per-card facts read from the visible result cards (no personal data).
CARDS_JS = r"""
() => {
  const feed = document.querySelector('div[role=feed]');
  if (!feed) return [];
  const links = [...feed.querySelectorAll('a[href*="/maps/place/"]')];
  return links.map(a => {
    let card = a.parentElement;
    while (card && card.parentElement !== feed) card = card.parentElement;
    const text = card ? card.innerText : '';
    const labels = card ? [...card.querySelectorAll('[aria-label]')].map(e => e.getAttribute('aria-label')) : [];
    const starLabel = labels.find(l => /stars?/i.test(l)) || null;
    return {
      name: a.getAttribute('aria-label'),
      href_has_data: /!1s0x[0-9a-f]+:0x[0-9a-f]+/.test(a.href),
      star_label: starLabel,
      has_rating: !!starLabel || /\b[0-5]\.\d\b/.test(text),
      has_review_count: (!!starLabel && /review/i.test(starLabel)) || /\(\d[\d,.]*\)/.test(text),
      has_phone: /(\+\d[\d\s-]{7,}|\(\d{3}\) \d{3}-\d{4}|\b0\d{2,4}[\s-]?\d{3,})/.test(text),
      has_hours: /(Open|Closed|Closes|Opens|24 hours)/.test(text),
      has_website: !!(card && card.querySelector('a[data-value="Website"], a[aria-label*="website" i]')),
      text_len: text.length,
    };
  });
}
"""

END_JS = r"""() => { const f = document.querySelector('div[role=feed]');
  return f ? /You've reached the end of the list/i.test(f.innerText) : false; }"""


def capture(city: str, mode: str, script: str, budget: Budget, scroll_steps: int = 12,
            save_bodies: bool = True) -> dict:
    """mode: 'headed' | 'headless' | 'offscreen'. Returns a summary dict; raw files go to captures/."""
    out = CAPTURES / f"{city}_{mode}"
    out.mkdir(parents=True, exist_ok=True)
    url = search_url(city)
    log: list[dict] = []
    full_urls: dict[int, str] = {}  # in memory only
    bodies: list[dict] = []
    block: list[str] = []
    doc_html: list[str] = []
    summary: dict = {"city": city, "mode": mode, "url": url}

    args = ["--window-position=-2400,-2400"] if mode == "offscreen" else []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=(mode == "headless"), args=args)
        ctx = browser.new_context(locale="en-US")  # fresh profile, no stored cookies
        page = ctx.new_page()

        def on_request(req):
            i = len(log)
            full_urls[i] = req.url
            req._la_idx = i  # type: ignore[attr-defined]
            hdr_names = sorted(req.headers.keys())
            log.append({"i": i, "t": round(time.time(), 3), "method": req.method,
                        "type": req.resource_type, "url": short_url(req.url),
                        "req_header_names": hdr_names})
            if urlsplit(req.url).path == "/search":
                log[-1]["req_headers"] = {k: (f"<omitted, {len(v)} chars>" if k in ("cookie", "x-client-data", "authorization", "x-maps-bgkey") else v)
                                          for k, v in req.headers.items()}

        def on_response(resp):
            req = resp.request
            i = getattr(req, "_la_idx", None)
            rec = log[i] if i is not None else {}
            ct = resp.headers.get("content-type", "")
            rec.update({"status": resp.status, "content_type": ct})
            size = None
            host = urlsplit(resp.url).netloc
            if "google" in host and (req.resource_type in ("xhr", "fetch", "document")
                                     or urlsplit(resp.url).path == "/search"):
                try:
                    body = resp.body()
                    size = len(body)
                    txt = body.decode("utf-8", "replace")
                    if req.resource_type == "document" and i == 0:
                        doc_html.append(txt)
                    if txt.startswith(")]}'"):
                        bodies.append({"i": i, "url": resp.url, "type": req.resource_type, "path": urlsplit(resp.url).path,
                                       "body": txt})
                    rec["prefix"] = txt[:6]
                except Exception as e:  # noqa: BLE001
                    rec["body_error"] = str(e)[:80]
            else:
                cl = resp.headers.get("content-length")
                size = int(cl) if cl and cl.isdigit() else None
            rec["body_size"] = size
            sig = looks_blocked(resp.status, resp.url, None)
            if sig and "google" in host:
                block.append(sig)

        page.on("request", on_request)
        page.on("response", on_response)

        budget.nav(script, urlsplit(url).path)
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(2500)
        summary["landed_url"] = short_url(page.url)
        summary["user_agent"] = page.evaluate("navigator.userAgent")

        # consent page?
        if "consent.google" in page.url:
            btns = page.evaluate("() => [...document.querySelectorAll('button, input[type=submit]')].map(b => (b.innerText||b.value||'').trim()).filter(Boolean)")
            summary["consent_buttons"] = btns
            rej = page.locator("button", has_text=re.compile(r"reject all|decline", re.I))
            if rej.count() == 0:
                summary["stop"] = "consent page without a reject button"
                browser.close()
                return summary
            rej.first.click()
            page.wait_for_load_state("domcontentloaded")
            page.wait_for_timeout(2500)
            summary["after_consent_url"] = short_url(page.url)
        else:
            summary["consent_buttons"] = None

        def check_block():
            vis = page.evaluate("() => document.body ? document.body.innerText.slice(0, 20000) : ''")
            sig = looks_blocked(None, page.url, vis)
            if not sig and page.locator("iframe[src*='recaptcha']").count():
                sig = "reCAPTCHA iframe present"
            if sig or block:
                (out / "BLOCK_evidence.txt").write_text(f"{sig or block}\n{page.url}\n\n{vis[:3000]}")
                browser.close()
                budget.block(script, sig or block[0])

        check_block()
        try:
            page.wait_for_selector("div[role=feed]", timeout=15000)
            summary["feed"] = True
        except Exception:  # noqa: BLE001
            summary["feed"] = False

        st = page.evaluate(FIND_STATE_JS)
        summary["state_top_len"] = st and st["topLen"]
        summary["state_path"] = st and st["path"]
        if st and st["payload"]:
            summary["state_payload_chars"] = len(st["payload"])
        summary["cards_initial"] = len(page.evaluate(CARDS_JS))

        steps = []
        no_growth = 0
        prev = summary["cards_initial"]
        for s in range(scroll_steps if summary["feed"] else 0):
            page.evaluate("() => { const f = document.querySelector('div[role=feed]'); f.scrollTop = f.scrollHeight; }")
            page.wait_for_timeout(int(random.uniform(1500, 2500)))
            n = len(page.evaluate(CARDS_JS))
            end = page.evaluate(END_JS)
            steps.append({"step": s + 1, "cards": n, "end_marker": end,
                          "log_len": len(log)})
            check_block()
            no_growth = no_growth + 1 if n == prev else 0
            prev = n
            if end or no_growth >= 2:
                break
        page.wait_for_timeout(1500)
        summary["scroll_steps"] = steps
        cards = page.evaluate(CARDS_JS)
        summary["cards_final"] = len(cards)
        summary["end_marker"] = page.evaluate(END_JS)
        summary["end_text"] = page.evaluate(r"""() => { const f = document.querySelector('div[role=feed]');
            if (!f) return null; const m = f.innerText.match(/You've reached the end of the list\.?/); return m ? m[0] : null; }""")
        (out / "cards.json").write_text(json.dumps(cards, indent=1))
        browser.close()

    # scrub per-session ids, then write log and prefixed bodies
    toks = collect_tokens([b["body"] for b in bodies] + list(full_urls.values())
                          + ([st["payload"]] if st and st.get("payload") else []))
    summary["session_token_sha8"] = sorted(sha8(t) for t in toks)
    W = lambda name, text: (out / name).write_text(scrub(text, toks))  # noqa: E731
    if st and st.get("payload"):
        W("embedded_state.txt", st["payload"])
    if doc_html:
        W("document.html", doc_html[0])
    W("network_log.json", json.dumps(log, indent=1))
    if save_bodies:
        for k, b in enumerate(bodies):
            safe = re.sub(r"[^a-z0-9]+", "_", b["path"].lower()).strip("_")[:40]
            W(f"xhr_{k:02d}_{b['type']}_{safe}.txt", b["body"])
    xhr = []
    for k, b in enumerate(bodies):
        q = parse_qsl(urlsplit(b["url"]).query, keep_blank_values=True)
        xhr.append({"k": k, "i": b["i"], "type": b["type"], "path": b["path"], "size": len(b["body"]),
                    "param_names": [n for n, _ in q],
                    "params": {n: ("<redacted>" if n in SESSIONISH | {"sig"} else v) for n, v in q}})
    W("prefixed_responses.json", json.dumps(xhr, indent=1))
    summary["prefixed_responses"] = [(x["k"], x["path"], x["size"]) for x in xhr]
    summary["requests_logged"] = len(log)
    summary["_full_urls"] = full_urls  # caller may use in memory; not written
    summary["_bodies"] = bodies
    W("summary.json", json.dumps({k: v for k, v in summary.items() if not k.startswith("_")}, indent=1))
    return summary
