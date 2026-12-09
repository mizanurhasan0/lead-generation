"""OpenStreetMap elements (one Overpass JSON element per line) to ``OpenPlace``.

The file is untrusted third-party data, written by anyone: every tag is type checked, links must
be http(s), and a record that cannot be understood is skipped, never guessed. A person's name or
a note in a tag is never copied; only the business facts below are read.
"""

import json
import re
import unicodedata
from typing import Final

from pydantic import ValidationError

from leadatlas.domain import (
    GeoPoint,
    OpenPlace,
    OpenSource,
    PhoneNormalizer,
    PhoneNumber,
    WebsiteClassifier,
    WebsiteKind,
)
from leadatlas.opendata.overture import MAX_TEXT, MAX_URL, Skip

KINDS: Final = ("shop", "amenity", "office", "tourism", "craft", "healthcare", "leisure")
"""The tags that make an element a business, most telling first."""

NAME_TAGS: Final = ("name", "name:en", "name:bn", "brand", "operator")
PHONE_TAGS: Final = ("phone", "contact:phone", "mobile", "contact:mobile")
EMAIL_TAGS: Final = ("email", "contact:email")
SITE_TAGS: Final = ("website", "contact:website", "url")
SOCIAL_TAGS: Final = (
    ("facebook", "https://www.facebook.com/"),
    ("contact:facebook", "https://www.facebook.com/"),
    ("instagram", "https://www.instagram.com/"),
    ("contact:instagram", "https://www.instagram.com/"),
)
ADDRESS_TAGS: Final = (
    "addr:housenumber", "addr:street", "addr:suburb", "addr:neighbourhood", "addr:city",
)  # fmt: skip
_EMAIL: Final = re.compile(r"[^@\s,;<>\"']+@[^@\s,;<>\"']+\.[A-Za-z]{2,}")
_URL: Final = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_HANDLE: Final = re.compile(r"[A-Za-z0-9._-]{3,60}")
_SPLIT: Final = re.compile(r"[;,]")

type Json = dict[str, object]


def _storable(value: str) -> bool:
    """No control characters or lone surrogates: PostgreSQL text cannot hold NUL or either."""
    return not any(unicodedata.category(c) in {"Cc", "Cs"} for c in value)


def _dict(value: object) -> Json:
    return value if isinstance(value, dict) else {}


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    clean = "".join(c if _storable(c) else " " for c in value)
    return " ".join(clean.split())[:MAX_TEXT] or None


def _words(value: object) -> str | None:
    text = _text(value)
    return None if text is None else text.replace("_", " ").lower()


def _values(tags: Json, keys: tuple[str, ...]) -> list[str]:
    """Every value of ``keys``; ``a;b`` lists are split."""
    found: list[str] = []
    for key in keys:
        raw = tags.get(key)
        if isinstance(raw, str):
            found += [part.strip() for part in _SPLIT.split(raw) if part.strip()]
    return found


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _closed(tags: Json) -> bool:
    return any(tags.get(k) == "yes" for k in ("disused", "abandoned")) or (
        tags.get("opening_hours") == "off"
    )


class OsmParser:
    """Parses one element line; phones and websites go through the injected domain ports."""

    def __init__(
        self, phones: PhoneNormalizer, websites: WebsiteClassifier, region: str | None
    ) -> None:
        self._phones = phones
        self._websites = websites
        self._region = region

    def read(self, line: str) -> OpenPlace | Skip:
        """The place on ``line``, or why there is none."""
        try:
            return self._place(_dict(json.loads(line.strip("\x1e \r\n"))))
        except (ValueError, ValidationError, RecursionError):
            return Skip.UNUSABLE

    def _place(self, element: Json) -> OpenPlace | Skip:
        tags = _dict(element.get("tags"))
        kind, osm_id = _text(element.get("type")), element.get("id")
        centre = _dict(element.get("center"))
        lat = _number(element.get("lat", centre.get("lat")))
        lng = _number(element.get("lon", centre.get("lon")))
        name = next((n for key in NAME_TAGS if (n := _text(tags.get(key)))), None)
        if None in (name, kind, lat, lng) or not isinstance(osm_id, int):
            return Skip.UNUSABLE
        assert name is not None and lat is not None and lng is not None  # noqa: S101 - for mypy
        if _closed(tags):
            return Skip.CLOSED
        category, path = self._category(tags)
        website, social = self._links(tags)
        return OpenPlace(
            source_id=f"osm:{kind}/{osm_id}",
            source=OpenSource.OSM,
            name=name,
            category=category,
            category_path=path,
            address=self._address(tags),
            location=GeoPoint.model_validate({"lat": lat, "lng": lng}),
            phone=self._phone(tags),
            email=self._email(tags),
            website_url=website,
            social_url=social,
            confidence=None,
        )

    @staticmethod
    def _category(tags: Json) -> tuple[str | None, str | None]:
        """The first business tag's value, with its key and the cuisine as the path."""
        for key in KINDS:
            value = _words(tags.get(key))
            if value and value not in {"yes", "no"}:
                cuisine = _words(tags.get("cuisine"))
                parts = (key, value, *((cuisine,) if cuisine and cuisine != value else ()))
                return value, " > ".join(parts)
        return None, None

    @staticmethod
    def _address(tags: Json) -> str | None:
        full = _text(tags.get("addr:full"))
        parts = [_text(tags.get(key)) for key in ADDRESS_TAGS]
        return full or ", ".join(p for p in parts if p) or None

    def _phone(self, tags: Json) -> PhoneNumber | None:
        for raw in _values(tags, PHONE_TAGS):
            phone = self._phones.normalize(raw, self._region)
            if phone is not None and phone.is_valid:
                return phone
        return None

    @staticmethod
    def _email(tags: Json) -> str | None:
        for raw in _values(tags, EMAIL_TAGS):
            if len(raw) <= MAX_TEXT and _EMAIL.fullmatch(raw) and _storable(raw):
                return raw.lower()
        return None

    def _links(self, tags: Json) -> tuple[str | None, str | None]:
        """``(own website, social page)``; a social page listed as website is not a website."""
        website = social = None
        for url in _values(tags, SITE_TAGS):
            if len(url) > MAX_URL or not _URL.fullmatch(url) or not _storable(url):
                continue
            kind = self._websites.classify(url)
            if kind is WebsiteKind.SITE:
                website = website or url
            elif kind is WebsiteKind.SOCIAL_ONLY:
                social = social or url
        for key, base in SOCIAL_TAGS:
            raw = _text(tags.get(key))
            if social or raw is None:
                continue
            if len(raw) <= MAX_URL and _URL.fullmatch(raw) and _storable(raw):
                social = raw
            elif _HANDLE.fullmatch(raw):
                social = base + raw
        return website, social
