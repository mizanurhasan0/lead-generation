"""URL dedup key (04-enrich.md section 4.4)."""

from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit

TRACKING_PARAMS = frozenset({
    "gclid", "gbraid", "wbraid", "gad_source", "fbclid", "msclkid", "yclid", "igshid", "srsltid",
    "mc_cid", "mc_eid", "_ga", "_gl", "ref",
})  # fmt: skip
INDEX_FILES = ("index.html", "index.htm", "index.php", "default.aspx")
DEFAULT_PORTS = {"http": 80, "https": 443}
_PATH_SAFE = "/:@!$&'()*+,;=-._~"


def is_tracking(name: str) -> bool:
    """Return whether a query parameter only tracks the visit."""
    lower = name.lower()
    return lower.startswith("utm_") or lower in TRACKING_PARAMS


def strip_tracking(query: str) -> str:
    """Return the query without tracking parameters, other parameters kept in order."""
    kept = [(k, v) for k, v in parse_qsl(query, keep_blank_values=True) if not is_tracking(k)]
    return urlencode(kept)


def dedup_key(url: str) -> str:
    """Return ``host + path + "?" + query`` normalised so equivalent URLs compare equal."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower().removesuffix(".").removeprefix("www.")
    try:
        port = parts.port
    except ValueError:
        port = None
    if port is not None and port != DEFAULT_PORTS.get(parts.scheme.lower()):
        host = f"{host}:{port}"
    path = quote(unquote(parts.path), safe=_PATH_SAFE)
    for index in INDEX_FILES:
        if path.lower().endswith("/" + index):
            path = path[: -len(index)]
            break
    path = path.rstrip("/")
    query = sorted(
        (k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not is_tracking(k)
    )
    return f"{host}{path}?{urlencode(query)}"
