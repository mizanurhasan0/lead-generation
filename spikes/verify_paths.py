"""Offline check of research-note index paths against captured payloads (no network).

Loads every ``)]}'``-prefixed search payload under captures/ (embedded state,
scroll XHRs, S1 replays), locates business records, and for each Place field
tries the index paths reported in docs/research (gosom = G, ghostmap = H) plus
paths observed here (OBS). A path "works" on a record when the value exists
and passes a type/shape validator. Prints a Markdown table and writes
captures/verify_results.json. Only types/shapes are printed for anything that
could be personal; business names and addresses are public.

    uv run --with playwright --with httpx verify_paths.py
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

CAP = Path(__file__).with_name("captures")
DATA_ID = re.compile(r"^0x[0-9a-f]+:0x[0-9a-f]+$")
PID = re.compile(r"^[CG]h[A-Za-z0-9_-]{18,}$")


def get(node, path):
    for k in path:
        if isinstance(node, list) and isinstance(k, int) and -len(node) <= k < len(node):
            node = node[k]
        else:
            return None
    return node


def load(path: Path):
    t = path.read_text()
    return json.loads(t[t.index("\n") + 1:]), t[: t.index("\n") + 1]


def records(d) -> tuple[str, list]:
    """Return (layout, records). Two layouts were observed."""
    out = []
    if len(d) > 64 and isinstance(d[64], list):
        out = [get(it, [1]) for it in d[64]]
        return "root[64][i][1]", [r for r in out if isinstance(r, list) and DATA_ID.match(str(get(r, [10])))]
    lst = get(d, [0, 1]) or []
    out = [get(it, [14]) for it in lst[1:]]  # G: skip first element, item[14]
    out = [r for r in out if isinstance(r, list) and DATA_ID.match(str(get(r, [10])))]
    return ("root[0][1][1:][14]" if out else "none"), out


def is_str(v):
    return isinstance(v, str) and v.strip() != ""


def is_url(v):
    return isinstance(v, str) and v.startswith("http")


def strlist(v):
    return isinstance(v, list) and len(v) > 0 and all(isinstance(x, str) for x in v)


def hours_ok(v):
    return isinstance(v, list) and len(v) >= 1 and all(isinstance(x, list) and isinstance(get(x, [0]), str) for x in v)


def num(lo, hi):
    return lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi


# field -> list of (label, path, validator)
CANDIDATES = {
    "place_id": [("G/H 78", [78], lambda v: bool(PID.match(str(v)))), ("OBS 227.0.4", [227, 0, 4], lambda v: bool(PID.match(str(v))))],
    "data_id": [("G 10 / H 10 ('CID')", [10], lambda v: bool(DATA_ID.match(str(v)))), ("OBS 227.0.0", [227, 0, 0], lambda v: bool(DATA_ID.match(str(v))))],
    "cid (decimal)": [("G root[25][3][0][13][0][0][1] (place page; tried on record)", [25, 3, 0, 13, 0, 0, 1], is_str)],
    "kg_id": [("H 89", [89], lambda v: is_str(v) and v.startswith("/g/") or is_str(v) and v.startswith("/m/"))],
    "name": [("G/H 11", [11], is_str)],
    "categories": [("G/H 13", [13], strlist)],
    "result_type": [("H 88.1", [88, 1], lambda v: is_str(v) and v.startswith("SearchResult."))],
    "address.full": [("G 18 (name-prefixed)", [18], is_str), ("H 39 formatted", [39], is_str)],
    "address.lines": [("H 2.0", [2, 0], is_str), ("H 2.1", [2, 1], is_str)],
    "address.street": [("H 82.1", [82, 1], is_str), ("G 183.1.1", [183, 1, 1], is_str)],
    "address.city": [("H 166", [166], is_str), ("G 183.1.3", [183, 1, 3], is_str), ("OBS 82.3", [82, 3], is_str)],
    "address.postal_code": [("H/G 183.1.4", [183, 1, 4], is_str)],
    "address.region": [("H/G 183.1.5", [183, 1, 5], is_str)],
    "address.country_code": [("G 183.1.6", [183, 1, 6], lambda v: is_str(v) and len(v) == 2), ("H 243", [243], lambda v: is_str(v) and len(v) == 2)],
    "address.neighborhood": [("G 183.1.0", [183, 1, 0], is_str), ("OBS 14", [14], is_str)],
    "lat": [("G/H 9.2", [9, 2], num(-90, 90))],
    "lng": [("G/H 9.3", [9, 3], num(-180, 180))],
    "phone": [("G/H 178.0.0", [178, 0, 0], is_str), ("H 178.0.3 digits", [178, 0, 3], is_str)],
    "website": [("G/H 7.0", [7, 0], is_url), ("H 7.1 domain", [7, 1], is_str)],
    "rating": [("G/H 4.7", [4, 7], num(0, 5))],
    "review_count": [("G/H 4.8", [4, 8], num(0, 10**8)), ("H fallback 4.3.1 text", [4, 3, 1], is_str)],
    "price": [("G/H 4.2", [4, 2], is_str), ("H 4.9.0 histogram", [4, 9, 0], lambda v: v is not None)],
    "hours": [("G/H 203.0", [203, 0], hours_ok), ("G fallback 34.1", [34, 1], lambda v: v is not None)],
    "status_text": [("G 34.4.4", [34, 4, 4], is_str), ("G fallback 88.0", [88, 0], is_str),
                    ("H 203.1.8.0 short", [203, 1, 8, 0], is_str), ("H 203.1.4.0 full", [203, 1, 4, 0], is_str)],
    "plus_code": [("G 183.2.2.0", [183, 2, 2, 0], is_str)],
    "timezone": [("G/H 30", [30], lambda v: is_str(v) and "/" in v)],
    "description": [("G 32.1.1", [32, 1, 1], is_str)],
    "reservation_url": [("G 46", [46], lambda v: v is not None), ("H 46.0.0", [46, 0, 0], is_url)],
    "order_url": [("H 75.0 (entries)", [75, 0], lambda v: isinstance(v, list) and len(v) > 0),
                  ("G 75.0.x.2 (x=0)", [75, 0, 0, 2], lambda v: v is not None),
                  ("OBS 75.0.1.2.0.1.2.0", [75, 0, 1, 2, 0, 1, 2, 0], is_url)],
    "menu_url": [("G 38", [38], lambda v: v is not None)],
    "thumbnail_url": [("G 171.0 images", [171, 0], lambda v: v is not None), ("H 37.0.0.6.0", [37, 0, 0, 6, 0], is_url)],
    "attributes": [("G/H 100.1", [100, 1], lambda v: isinstance(v, list) and len(v) > 0)],
    "language": [("H 110", [110], is_str)],
}


def shape(v) -> str:
    if v is None:
        return "null"
    if isinstance(v, list):
        return f"list[{len(v)}]"
    return type(v).__name__


def main() -> None:
    sources = []
    for f in sorted(CAP.rglob("*.txt")):
        if f.name.startswith(("xhr_", "embedded_state")) or f.parent.name == "s1":
            if "search" not in f.name and not f.name.startswith("embedded_state") and f.parent.name != "s1":
                continue
            try:
                d, prefix = load(f)
            except Exception:  # noqa: BLE001
                continue
            layout, recs = records(d)
            if recs:
                group = ("dhaka" if "dhaka" in str(f).lower() or f.name.startswith("D_") else "austin")
                sources.append((f.relative_to(CAP).as_posix(), layout, group, prefix, recs))

    print("## Sources\n")
    print("| file | layout | records |\n|---|---|---|")
    for name, layout, group, prefix, recs in sources:
        print(f"| {name} | {layout} | {len(recs)} |")

    stats = defaultdict(lambda: defaultdict(lambda: [0, 0]))  # (field,label) -> bucket -> [hit, total]
    examples: dict = {}
    for name, layout, group, prefix, recs in sources:
        bucket = f"{group}|{'legacy' if layout.startswith('root[0]') else 'r64'}"
        if name.startswith("s1/") and "bare_headers" in name:
            bucket = "austin|r64-pythonUA"
        if "headless" in name:
            bucket = "austin|r64-headless"
        for r in recs:
            for field, cands in CANDIDATES.items():
                for label, path, ok in cands:
                    v = get(r, path)
                    hit = bool(ok(v)) if v is not None else False
                    s = stats[(field, label)][bucket]
                    s[1] += 1
                    s[0] += hit
                    if hit and (field, label) not in examples:
                        examples[(field, label)] = v
    buckets = sorted({b for v in stats.values() for b in v})
    print("\n## Path verification (hits / records)\n")
    print("| field | path tried | " + " | ".join(buckets) + " | verdict | example shape |")
    print("|---|---|" + "---|" * len(buckets) + "---|---|")
    out = []
    personal_safe = {"name", "categories", "address.full", "address.lines", "address.street", "address.city",
                     "address.postal_code", "address.region", "address.country_code", "address.neighborhood",
                     "timezone", "result_type", "language", "lat", "lng", "rating", "review_count", "price", "status_text"}
    for (field, label), bs in stats.items():
        cells, any_hit, all_r64 = [], 0, []
        for b in buckets:
            h, t = bs.get(b, [0, 0])
            cells.append(f"{h}/{t}" if t else "-")
            any_hit += h
            if "pythonUA" not in b and "headless" not in b and t:
                all_r64.append(h / t)
        frac = sum(all_r64) / len(all_r64) if all_r64 else 0
        verdict = "no" if any_hit == 0 else ("yes" if frac >= 0.6 else "partly")
        ex = examples.get((field, label))
        exs = shape(ex)
        if ex is not None and field in personal_safe and not isinstance(ex, list):
            exs += f" e.g. {str(ex)[:40]!r}"
        print(f"| {field} | {label} | " + " | ".join(cells) + f" | {verdict} | {exs} |")
        out.append({"field": field, "path": label, "buckets": {b: bs.get(b) for b in buckets}, "verdict": verdict, "shape": exs})
    (CAP / "verify_results.json").write_text(json.dumps(out, indent=1))

    # layout comparison: do legacy and r64 records share the same index layout?
    leg = [r for n, l, g, p, rs in sources if l.startswith("root[0]") for r in rs]
    r64 = {get(r, [10]): r for n, l, g, p, rs in sources if l.startswith("root[64]") for r in rs}
    same = diff = 0
    for r in leg:
        o = r64.get(get(r, [10]))
        if o is None:
            continue
        for idx in (7, 9, 10, 11, 13, 18, 30, 39, 78, 178, 183, 203):
            a, b = get(r, [idx]), get(o, [idx])
            if (a is None) == (b is None):
                same += 1
            else:
                diff += 1
    print(f"\nLayout check legacy vs root[64] (same CID, 12 key indexes): presence agrees {same}, differs {diff}")
    if leg and r64:
        o = next(iter(r64.values()))
        print(f"record length: legacy {len(leg[0])}, root[64] {len(o)}")

    # website wrapped in a redirect?
    webs = [get(r, [7, 0]) for *_, rs in sources for r in rs if get(r, [7, 0])]
    print(f"websites: {len(webs)}, wrapped in /url?q= : {sum('/url?' in w for w in webs)}")
    # cid derivation from data_id
    print("cid: not present inside records; derive as int(data_id.split(':')[1], 16) (see findings)")


if __name__ == "__main__":
    main()
