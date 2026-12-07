"""Build trimmed test fixtures from raw captures (offline, no requests).

Each fixture keeps the exact anti-JSON prefix and the outer array structure
of the real payload, but keeps at most 5 business records and removes:
owner data (record idx 57, 157), account-like numeric ids (181.6, 227.0.6),
review snippets / review blocks (142, 175), photo-post metadata (37 is cut
down to the thumbnail URL slot 37.0.0.6.0; 72 nulled), ad click items, and
any profile-photo / contributor URLs. Session ids were already replaced by
EI_<sha8> / VED_REDACTED placeholders at capture time.

    python3 make_fixtures.py
"""
from __future__ import annotations

import json
import re
from pathlib import Path

HERE = Path(__file__).parent
CAP = HERE / "captures"
DEST = HERE.parent / "backend/tests/fixtures/google"
DATA_ID = re.compile(r"^0x[0-9a-f]+:0x[0-9a-f]+$")
PERSONAL_URL = re.compile(r"/contrib/|googleusercontent\.com/a[-/]|lh\d\.googleusercontent\.com/-")
ACCOUNT_ID = re.compile(r"^1\d{20}$")
CAPTURE_DATE = "2026-11-27"


def setp(node, path, val):
    for k in path[:-1]:
        if not (isinstance(node, list) and k < len(node)):
            return
        node = node[k]
    if isinstance(node, list) and path[-1] < len(node):
        node[path[-1]] = val


def clean_record(r: list) -> list:
    for idx in (57, 157, 142, 175, 72):
        setp(r, [idx], None)
    setp(r, [181, 6], None)
    setp(r, [227, 0, 6], None)
    try:
        photo = r[37][0][0]
        r[37] = [[[None] * 6 + [[photo[6][0]]]]]
    except (TypeError, IndexError):
        pass

    def scrub(n):
        if isinstance(n, list):
            for i, x in enumerate(n):
                if isinstance(x, str) and (PERSONAL_URL.search(x) or ACCOUNT_ID.match(x)):
                    n[i] = None
                else:
                    scrub(x)
    scrub(r)
    return r


def is_rec(r) -> bool:
    return isinstance(r, list) and len(r) > 11 and isinstance(r[10], str) and bool(DATA_ID.match(r[10]))


def trim(src: Path) -> tuple[str, int, str]:
    t = src.read_text()
    prefix, d = t[: t.index("\n") + 1], json.loads(t[t.index("\n") + 1:])
    if len(d) > 64 and isinstance(d[64], list):
        items = [it for it in d[64] if isinstance(it, list) and len(it) > 1 and is_rec(it[1])][:5]
        for it in items:
            clean_record(it[1])
        d[64] = items
        layout, n = "root[64][i][1]", len(items)
    elif isinstance(d[0], list) and len(d[0]) > 1 and isinstance(d[0][1], list):
        head, rest = d[0][1][:1], [it for it in d[0][1][1:] if isinstance(it, list) and len(it) > 14 and is_rec(it[14])][:5]
        for it in rest:
            clean_record(it[14])
        d[0][1] = head + rest
        layout, n = ("root[0][1][1:][14] (legacy)" if rest else "no records"), len(rest)
    else:
        layout, n = "no records", 0
    clean_record(d)  # global pass: profile URLs / account-like ids anywhere
    # root[16] carries the top result's decimal CID etc.; keep. Drop ad items anywhere at root[64] already.
    return prefix + json.dumps(d, ensure_ascii=False, separators=(",", ":")), n, layout


FIXTURES = [
    ("search_state_austin", "austin_headed/embedded_state.txt", "coffee shop", (30.2672, -97.7431),
     "embedded state: APP_INITIALIZATION_STATE[3].tg[2], identical to the body of the page's <link rel=preload> /search request; headed Chrome"),
    ("search_state_dhaka", "dhaka_headed/embedded_state.txt", "restaurant", (23.7806, 90.4074),
     "embedded state (headed Chrome)"),
    ("search_page_austin_offset20", "austin_headed/xhr_06_search.txt", "coffee shop", (30.2672, -97.7431),
     "scroll-time XHR GET /search?tbm=map (pb 8i20), headed Chrome"),
    ("search_page_dhaka_offset20", "dhaka_headed/xhr_06_xhr_search.txt", "restaurant", (23.7806, 90.4074),
     "scroll-time XHR GET /search?tbm=map (pb 8i20), headed Chrome"),
    ("search_last_page_austin_offset140", "s1/A_off140.txt", "coffee shop", (30.2672, -97.7431),
     "plain-httpx replay, offset 140: short last page (5 records)"),
    ("search_past_end_austin_offset200", "s1/A_off200.txt", "coffee shop", (30.2672, -97.7431),
     "plain-httpx replay, offset 200: past the end, no root[64]"),
    ("search_state_austin_headless_limited", "austin_headless/embedded_state.txt", "coffee shop", (30.2672, -97.7431),
     "embedded state in headless Chrome: limited view (no review_count, 1-day hours)"),
    ("search_page_austin_python_ua_limited", "s1/A_bare_headers_off0.txt", "coffee shop", (30.2672, -97.7431),
     "plain-httpx replay with httpx default User-Agent: limited view (no review_count, website wrapped in /url?q=)"),
    ("search_page_austin_legacy_layout", "s1/A_keep_4_7_8_10_24.txt", "coffee shop", (30.2672, -97.7431),
     "plain-httpx replay with pruned pb (no block 34): records at root[0][1][1:][14] instead of root[64]"),
]


def main() -> None:
    DEST.mkdir(parents=True, exist_ok=True)
    for name, src, q, center, note in FIXTURES:
        body, n, layout = trim(CAP / src)
        out = DEST / f"{name}.txt"
        out.write_text(body)
        meta = {"capture_date": CAPTURE_DATE, "query": q, "center": {"lat": center[0], "lng": center[1]},
                "zoom": 14, "hl": "en", "gl": "bd (server-chosen from client IP)", "source_type": note,
                "record_layout": layout, "record_count": n, "bytes": out.stat().st_size,
                "trimmed": ("kept prefix and outer structure; kept first <=5 business records (ads dropped); "
                            "nulled owner data (57, 157), account-like ids (181.6, 227.0.6), review data (142, 175), "
                            "photo-post metadata (37 reduced to 37.0.0.6.0, 72 nulled), profile/contributor URLs; "
                            "session ids replaced by EI_<sha8>/VED_REDACTED; no cookies were ever captured")}
        (DEST / f"{name}.meta.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False) + "\n")
        print(f"{name}: {n} records, {out.stat().st_size} bytes, {layout}")


if __name__ == "__main__":
    main()
