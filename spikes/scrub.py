"""Remove per-session identifiers before anything is written to disk.

Scrubbed: the page/event id ("ei", root[7] of each payload and inside pb as
``!1s<ei>:<n>``), ``psi``/``ech``/``sig`` query values, and "ved" click tokens
(``0ahUKE...``/``2ahUKE...``). Each is replaced by a placeholder; only a short
sha256 prefix is kept so two sessions can be compared without storing values.
Cookies are never captured at all (only header *names* are logged).
"""
from __future__ import annotations

import hashlib
import json
import re

VED = re.compile(r"[0-9]ahUKE[A-Za-z0-9_-]{10,}")
QS = re.compile(r"\b(psi|ech|sig)=([^&\s\"\\]+)")
PB_EI = re.compile(r"(?:!1s|!17s|p:)([A-Za-z0-9_-]{20,24}):\d+")


def sha8(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()[:8]


def collect_tokens(texts: list[str]) -> set[str]:
    toks: set[str] = set()
    for t in texts:
        toks.update(PB_EI.findall(t))
        if t.startswith(")]}'"):
            try:
                d = json.loads(t[t.index("\n") + 1:])
                if isinstance(d, list) and len(d) > 7 and isinstance(d[7], str) and 18 <= len(d[7]) <= 30:
                    toks.add(d[7])
            except Exception:  # noqa: BLE001
                pass
    return toks


def scrub(text: str, tokens: set[str]) -> str:
    for tok in tokens:
        text = text.replace(tok, f"EI_{sha8(tok)}")
    text = QS.sub(lambda m: f"{m.group(1)}=<redacted>", text)
    return VED.sub("VED_REDACTED", text)
