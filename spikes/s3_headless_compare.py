"""SPIKE S3: does headless Chrome get a "limited view" of Maps search results?

Runs the Austin search in installed Chrome with Playwright ``headless=True``
(modern headless, ``channel="chrome"``; user agent NOT modified), compares the
first 20 results against the headed S2 capture (captures/austin_headed), and,
if headless looks limited, runs once more in a headed window placed
off-screen (``--window-position=-2400,-2400``).

Metrics per mode, for the first 20 records of the embedded state payload and
for the first 20 visible result cards: share with review_count, rating,
phone, hours, website.

Budget: 1-2 browser navigations (hard cap enforced by budget.py).

    uv run --with playwright --with httpx s3_headless_compare.py
"""
from __future__ import annotations

import json
from pathlib import Path

from budget import Budget
from mapsbrowser import CAPTURES, capture

FIELDS = {"review_count": [4, 8], "rating": [4, 7], "phone": [178, 0, 0], "hours": [203, 0], "website": [7, 0]}


def get(n, path):
    for k in path:
        if isinstance(n, list) and k < len(n):
            n = n[k]
        else:
            return None
    return n


def payload_metrics(folder: Path) -> dict:
    t = (folder / "embedded_state.txt").read_text()
    d = json.loads(t[t.index("\n") + 1:])
    recs = [it[1] for it in d[64] if isinstance(it, list) and len(it) > 1 and isinstance(it[1], list)][:20]
    m = {f: f"{sum(get(r, p) is not None for r in recs)}/{len(recs)}" for f, p in FIELDS.items()}
    m["website_wrapped_/url?q="] = f"{sum(str(get(r, [7, 0]) or '').startswith('/url?') for r in recs)}/{len(recs)}"
    return m


def card_metrics(folder: Path) -> dict:
    cards = json.loads((folder / "cards.json").read_text())[:20]
    keys = ["has_review_count", "has_rating", "has_phone", "has_hours", "has_website"]
    return {k[4:]: f"{sum(bool(c[k]) for c in cards)}/{len(cards)}" for k in keys}


def recompute() -> dict:
    """Offline: rebuild the comparison from existing captures (no requests)."""
    rows = {"headed (S2)": "austin_headed", "headless": "austin_headless", "headed off-screen": "austin_offscreen"}
    res = {}
    for mode, name in rows.items():
        f = CAPTURES / name
        if f.exists():
            ua = json.loads((f / "summary.json").read_text())["user_agent"]
            res[mode] = {"user_agent": ua, "payload_first20": payload_metrics(f), "cards_first20": card_metrics(f)}
    return res


def main() -> None:
    import sys
    if "--offline" in sys.argv:
        r = recompute()
        (CAPTURES / "s3_result.json").write_text(json.dumps(r, indent=1))
        print(json.dumps(r, indent=1))
        return
    budget = Budget.load()
    rows = {"headed (S2)": CAPTURES / "austin_headed"}
    uas = {"headed (S2)": json.loads((CAPTURES / "austin_headed/summary.json").read_text())["user_agent"]}
    s = capture("austin", "headless", "s3", budget, scroll_steps=3)
    rows["headless"] = CAPTURES / "austin_headless"
    uas["headless"] = s["user_agent"]
    pm = payload_metrics(rows["headless"])
    limited = pm["review_count"] != payload_metrics(rows["headed (S2)"])["review_count"]
    if limited:
        s2 = capture("austin", "offscreen", "s3", budget, scroll_steps=3)
        rows["headed off-screen"] = CAPTURES / "austin_offscreen"
        uas["headed off-screen"] = s2["user_agent"]
    result = {mode: {"user_agent": uas[mode], "payload_first20": payload_metrics(f),
                     "cards_first20": card_metrics(f)} for mode, f in rows.items()}
    result["headless_limited"] = limited
    (CAPTURES / "s3_result.json").write_text(json.dumps(result, indent=1))
    print(json.dumps(result, indent=1))
    print(f"budget: nav {budget.nav_count}, http {budget.http_count}")


if __name__ == "__main__":
    main()
