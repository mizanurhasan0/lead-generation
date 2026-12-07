"""Overture ``place`` features (GeoJSON sequence) to ``OpenPlace``.

The file is untrusted third-party data: every field is type checked, links must be http(s) and
a record that cannot be understood is skipped, never guessed.
"""

import json
import re
import unicodedata
from enum import Enum
from typing import Final

from pydantic import ValidationError

from leadatlas.domain import (
    GeoPoint,
    OpenPlace,
    PhoneNormalizer,
    PhoneNumber,
    WebsiteClassifier,
    WebsiteKind,
)

MAX_TEXT: Final = 300
MAX_URL: Final = 500
LNG_LAT: Final = 2
CLOSED: Final = frozenset({"permanently_closed", "temporarily_closed", "closed"})
_EMAIL: Final = re.compile(r"[^@\s,;<>\"']+@[^@\s,;<>\"']+\.[A-Za-z]{2,}")
_URL: Final = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)

type Json = dict[str, object]


class Skip(Enum):
    """Why a line gave no place."""

    CLOSED = "closed"
    UNUSABLE = "unusable"


def _storable(value: str) -> bool:
    """No control characters or lone surrogates: PostgreSQL text cannot hold NUL or either."""
    return not any(unicodedata.category(c) in {"Cc", "Cs"} for c in value)


def _dict(value: object) -> Json:
    return value if isinstance(value, dict) else {}


def _list(value: object) -> list[object]:
    return value if isinstance(value, list) else []


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    clean = "".join(c if _storable(c) else " " for c in value)
    return " ".join(clean.split())[:MAX_TEXT] or None


def _urls(value: object) -> list[str]:
    return [
        v
        for v in _list(value)
        if isinstance(v, str) and len(v) <= MAX_URL and _URL.fullmatch(v) and _storable(v)
    ]


def _words(value: object) -> str | None:
    text = _text(value)
    return None if text is None else text.replace("_", " ").lower()


def _confidence(value: object) -> float | None:
    """The stated number in 0 to 1; ``None`` otherwise (``true`` is not 1.0, NaN is unknown)."""
    if isinstance(value, bool) or not isinstance(value, int | float) or not 0 <= value <= 1:
        return None
    return value


def _closed(status: object) -> bool:
    return isinstance(status, str) and status in CLOSED


def _category(props: Json) -> tuple[str | None, str | None]:
    """The primary category and its path, from ``taxonomy`` or the older ``categories``."""
    taxonomy, categories = _dict(props.get("taxonomy")), _dict(props.get("categories"))
    primary = _words(
        taxonomy.get("primary") or categories.get("primary") or props.get("basic_category")
    )
    parts = [_words(p) for p in _list(taxonomy.get("hierarchy"))]
    parts += [primary, _words(props.get("basic_category"))]
    path = " > ".join(dict.fromkeys(p for p in parts if p))
    return primary, path or None


class OvertureParser:
    """Parses one feature line; phones and websites go through the injected domain ports."""

    def __init__(
        self, phones: PhoneNormalizer, websites: WebsiteClassifier, region: str | None
    ) -> None:
        self._phones = phones
        self._websites = websites
        self._region = region

    def parse_line(self, line: str) -> OpenPlace | None:
        """Return the place on ``line``, or ``None`` when it is closed or unusable."""
        result = self.read(line)
        return result if isinstance(result, OpenPlace) else None

    def read(self, line: str) -> OpenPlace | Skip:
        """The place on ``line``, or why there is none."""
        try:
            feature = _dict(json.loads(line.strip("\x1e \r\n")))
            return self._place(feature)
        except (ValueError, ValidationError, RecursionError):
            return Skip.UNUSABLE

    def _place(self, feature: Json) -> OpenPlace | Skip:
        props = _dict(feature.get("properties"))
        coords = _list(_dict(feature.get("geometry")).get("coordinates"))
        name = _text(_dict(props.get("names")).get("primary"))
        source_id = _text(feature.get("id") or props.get("id"))
        if name is None or source_id is None or len(coords) < LNG_LAT:
            return Skip.UNUSABLE
        if _closed(props.get("operating_status")):
            return Skip.CLOSED
        address = _dict(next(iter(_list(props.get("addresses"))), None))
        category, path = _category(props)
        website, social = self._links(props)
        return OpenPlace(
            source_id=source_id,
            name=name,
            category=category,
            category_path=path,
            address=", ".join(
                filter(None, (_text(address.get("freeform")), _text(address.get("locality"))))
            )
            or None,
            location=GeoPoint.model_validate({"lat": coords[1], "lng": coords[0]}),
            phone=self._phone(props, _text(address.get("country")) or self._region),
            email=self._email(props),
            website_url=website,
            social_url=social,
            confidence=_confidence(props.get("confidence")),
        )

    def _phone(self, props: Json, region: str | None) -> PhoneNumber | None:
        for raw in _list(props.get("phones")):
            if isinstance(raw, str):
                phone = self._phones.normalize(raw, region)
                if phone is not None and phone.is_valid:
                    return phone
        return None

    def _email(self, props: Json) -> str | None:
        for raw in _list(props.get("emails")):
            if isinstance(raw, str) and len(raw) <= MAX_TEXT:
                email = raw.strip()
                if _EMAIL.fullmatch(email) and _storable(email):
                    return email.lower()
        return None

    def _links(self, props: Json) -> tuple[str | None, str | None]:
        """``(own website, social page)``; a social page listed as website is not a website."""
        website = social = None
        for url in _urls(props.get("websites")):
            kind = self._websites.classify(url)
            if kind is WebsiteKind.SITE:
                website = website or url
            elif kind is WebsiteKind.SOCIAL_ONLY:
                social = social or url
        return website, social or next(iter(_urls(props.get("socials"))), None)
