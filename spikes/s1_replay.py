"""SPIKE S1: can the paginated Maps search request be replayed without a browser?

Takes the scroll-time ``/search?tbm=map`` request observed in S2 (from the
scrubbed capture captures/austin_headed/prefixed_responses.json), removes the
per-session pieces (pb block 22 = page/event id, pb block 50 = echoed filter
chips with click tokens, psi/ech query values) and replays it with a plain
``httpx`` client: no cookies (jar cleared before every request), no
x-maps-bgkey (a BotGuard attestation header the browser adds; we deliberately
never replay it), no TLS impersonation.

Every request goes through budget.Budget.http() (3-6 s spacing, hard cap of 40
direct requests across all spikes). Any 429, /sorry/ redirect or
unusual-traffic body stops the run immediately.

    uv run --with playwright --with httpx s1_replay.py
"""
from __future__ import annotations

import copy
import json
import math
import re
import sys
from pathlib import Path
from urllib.parse import urlencode

import httpx

import pb
from budget import Budget, looks_blocked
from scrub import collect_tokens, scrub

HERE = Path(__file__).parent
OUT = HERE / "captures" / "s1"
CID = re.compile(r"^0x[0-9a-f]+:0x[0-9a-f]+$")
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36")  # as observed in S2
ORDINARY = {"Accept": "*/*", "Accept-Language": "en-US,en;q=0.9", "User-Agent": UA,
            "Referer": "https://www.google.com/"}
CITIES = {"austin": ("coffee shop", 30.2672, -97.7431), "dhaka": ("restaurant", 23.7806, 90.4074)}


def template() -> list:
    caps = json.loads((HERE / "captures/austin_headed/prefixed_responses.json").read_text())
    src = next(r for r in caps if r["path"] == "/search" and r.get("type", "xhr") == "xhr")
    tree = pb.parse(src["params"]["pb"])
    pb.remove(tree, 22)  # page/event-id references (session-specific)
    pb.remove(tree, 50)  # echoed filter chips carrying ved click tokens
    return tree


def altitude_for(lat: float, zoom: float, height_px: int = 768) -> float:
    """Inferred: pb 4.1.1 ('1d') is a camera distance in metres derived from zoom and latitude."""
    # Calibrated on the two observed values (Austin 27567.545, Dhaka 29208.542 at 14z).
    return 27567.54547138515 / math.cos(math.radians(30.2672)) * math.cos(math.radians(lat)) * 2 ** (14 - zoom)


def build(tree: list, city: str, offset: int | None, page_size: int = 20, alt: float | None = None,
          gl: str | None = "bd", minimal: bool = False, keep: set | None = None) -> str:
    q, lat, lng = CITIES[city]
    t = copy.deepcopy(tree)
    if minimal:
        t = [n for n in t if n[0] in (4, 7, 8)]
    if keep:
        t = [n for n in t if n[0] in keep]
    pb.setv(t, (4, 1, 1), "d", repr(alt if alt is not None else altitude_for(lat, 14)))
    pb.setv(t, (4, 1, 2), "d", repr(lng))
    pb.setv(t, (4, 1, 3), "d", repr(lat))
    pb.setv(t, (7,), "i", str(page_size))
    if offset:
        pb.setv(t, (8,), "i", str(offset))
    else:
        pb.remove(t, 8)
    params = {"tbm": "map", "authuser": "0", "hl": "en"}
    if gl:
        params["gl"] = gl
    params |= {"pb": pb.dump(t), "q": q}
    return "https://www.google.com/search?" + urlencode(params, safe="!:,")


def records(body: str) -> tuple[list, dict]:
    d = json.loads(body[body.index("\n") + 1:])
    info = {"root_len": len(d), "root64_len": len(d[64]) if len(d) > 64 and isinstance(d[64], list) else None}
    recs = []
    legacy = d[0][1] if isinstance(d[0], list) and len(d[0]) > 1 and isinstance(d[0][1], list) else []
    lrec = [it[14] for it in legacy if isinstance(it, list) and len(it) > 14 and isinstance(it[14], list)]
    info["legacy_root0_1_x_14"] = len(lrec)
    if not info["root64_len"]:
        recs = [r for r in lrec if len(r) > 11 and isinstance(r[10], str) and CID.match(r[10])]
    if info["root64_len"]:
        for it in d[64]:
            r = it[1] if isinstance(it, list) and len(it) > 1 and isinstance(it[1], list) else None
            if r and len(r) > 11 and isinstance(r[10], str) and CID.match(r[10]):
                recs.append(r)
    return recs, info


def run(budget: Budget, client: httpx.Client, name: str, url: str, headers: dict, results: list) -> list:
    budget.http("s1", "/search", name)
    client.cookies.clear()
    r = client.get(url, headers=headers)
    body = r.text
    res = {"name": name, "status": r.status_code, "content_type": r.headers.get("content-type"),
           "bytes": len(r.content), "prefix": body[:5], "set_cookie_names":
           sorted({c.split("=", 1)[0] for c in r.headers.get_list("set-cookie")}),
           "location": r.headers.get("location")}
    sig = looks_blocked(r.status_code, str(r.url) + " " + (res["location"] or ""),
                        None if body.startswith(")]}'") else body)
    if sig:
        res["block"] = sig
        results.append(res)
        (OUT / "results.json").write_text(json.dumps(results, indent=1))
        budget.block("s1", f"{name}: {sig}")
    recs = []
    if body.startswith(")]}'"):
        try:
            recs, info = records(body)
            res |= info
        except Exception as e:  # noqa: BLE001
            res["parse_error"] = str(e)[:120]
        (OUT / f"{name}.txt").write_text(scrub(body, collect_tokens([body])))
    else:
        (OUT / f"{name}.body_head.txt").write_text(body[:4000])
    res["records"] = len(recs)
    res["names"] = [x[11] for x in recs[:3]]
    res["with_rating"] = sum(1 for x in recs if len(x) > 4 and isinstance(x[4], list) and len(x[4]) > 7 and x[4][7] is not None)
    res["with_review_count"] = sum(1 for x in recs if len(x) > 4 and isinstance(x[4], list) and len(x[4]) > 8 and x[4][8] is not None)
    lats = [x[9][2] for x in recs if isinstance(x[9], list)]
    if lats:
        res["lat_range"] = [round(min(lats), 4), round(max(lats), 4)]
    res["cids"] = [x[10] for x in recs]
    results.append(res)
    print(json.dumps({k: v for k, v in res.items() if k != "cids"}))
    (OUT / "results.json").write_text(json.dumps(results, indent=1))
    return recs


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    budget = Budget.load()
    tree = template()
    rf = OUT / "results.json"
    results: list = json.loads(rf.read_text()) if rf.exists() else []
    only = set(sys.argv[1:])
    plan = [
        ("A_p1_off0", build(tree, "austin", 0), ORDINARY),
        ("A_p2_off20", build(tree, "austin", 20), ORDINARY),
        ("A_p3_off40", build(tree, "austin", 40), ORDINARY),
        ("A_bare_headers_off0", build(tree, "austin", 0), {}),
        ("A_minimal_pb_off0", build(tree, "austin", 0, minimal=True), ORDINARY),
        ("D_p1_off0", build(tree, "dhaka", 0), ORDINARY),
        ("A_off100", build(tree, "austin", 100), ORDINARY),
        ("A_off120", build(tree, "austin", 120), ORDINARY),
        ("A_off200", build(tree, "austin", 200), ORDINARY),
        ("A_size40_off0", build(tree, "austin", 0, page_size=40), ORDINARY),
        ("A_zoom16_off0", build(tree, "austin", 0, alt=altitude_for(30.2672, 16)), ORDINARY),
        ("A_no_gl_off0", build(tree, "austin", 0, gl=None), ORDINARY),
        ("A_off140", build(tree, "austin", 140), ORDINARY),
        ("A_off160", build(tree, "austin", 160), ORDINARY),
        ("A_off180", build(tree, "austin", 180), ORDINARY),
        ("D_off100", build(tree, "dhaka", 100), ORDINARY),
        ("D_off120", build(tree, "dhaka", 120), ORDINARY),
        ("A_ua_only_off0", build(tree, "austin", 0), {"User-Agent": UA}),
        ("A_keep_4_7_8_10_24", build(tree, "austin", 0, keep={4, 7, 8, 10, 24}), ORDINARY),
        ("A_keep_core_plus_12to37", build(tree, "austin", 0, keep={4, 7, 8, 10, 24, 12, 19, 20, 26, 30, 34, 37}), ORDINARY),
        ("A_keep_core_plus_12", build(tree, "austin", 0, keep={4, 7, 8, 10, 24, 12}), ORDINARY),
        ("A_keep_core_12_30_34_37", build(tree, "austin", 0, keep={4, 7, 8, 10, 24, 12, 30, 34, 37}), ORDINARY),
        ("A_keep_core_12_37", build(tree, "austin", 0, keep={4, 7, 8, 10, 24, 12, 37}), ORDINARY),
        ("A_keep_core_12_34", build(tree, "austin", 0, keep={4, 7, 8, 10, 24, 12, 34}), ORDINARY),
        ("A_keep_core_plus_42to77", build(tree, "austin", 0, keep={4, 7, 8, 10, 24, 42, 46, 47, 49, 59, 61, 67, 69, 77}), ORDINARY),
    ]
    with httpx.Client(http2=False, timeout=20, follow_redirects=False) as client:
        for name, url, hdr in plan:
            if (only and name not in only) or any(r["name"] == name for r in results):
                continue
            run(budget, client, name, url, hdr, results)
            if name == "A_p1_off0" and results[-1]["records"] == 0:
                print("Baseline replay returned no records; stopping as instructed.")
                break
    print(f"budget: nav {budget.nav_count}, http {budget.http_count}")


if __name__ == "__main__":
    main()
