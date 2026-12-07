"""Overture feature lines for tests (invented businesses)."""

import json

from leadatlas.enrich import DefaultWebsiteClassifier, LibPhoneNormalizer
from leadatlas.opendata import OvertureParser


def feature(source_id: str = "a1", **props: object) -> str:
    """One GeoJSON-sequence line; ``props`` replaces the default properties."""
    point = props.pop("at", (90.4106, 23.7808))
    base: dict[str, object] = {
        "names": {"primary": "Sample Kitchen"},
        "taxonomy": {"primary": "thai_restaurant", "hierarchy": ["food_and_drink", "restaurant"]},
        "addresses": [{"freeform": "12 Road 7", "locality": "Dhaka", "country": "BD"}],
        "phones": ["+8801712345678"],
        "emails": ["Hello@Sample.example"],
        "socials": ["https://www.facebook.com/12345"],
        "confidence": 0.9,
    }
    record = {
        "type": "Feature",
        "id": source_id,
        "geometry": {"type": "Point", "coordinates": point},
        "properties": base | props,
    }
    return "\x1e" + json.dumps(record) + "\n"


def parser() -> OvertureParser:
    """The parser as the composition root builds it."""
    return OvertureParser(LibPhoneNormalizer(), DefaultWebsiteClassifier(), "BD")
