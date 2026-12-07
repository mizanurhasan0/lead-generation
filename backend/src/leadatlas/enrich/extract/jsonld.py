"""JSON-LD value collection (04-enrich.md section 6, "JSON-LD")."""

import json
from collections.abc import Iterable

from leadatlas.enrich.extract.page import JsonLdValues

MAX_BLOCK_CHARS = 200_000
MAX_DEPTH = 12
MAX_NODES = 5_000
_SKIPPED_KEYS = frozenset({"author", "creator", "review", "reviews", "comment"})
_NAME_KEYS = ("name", "legalName", "alternateName")


class _Collector:
    def __init__(self) -> None:
        self.nodes = 0
        self.emails: list[str] = []
        self.telephones: list[str] = []
        self.same_as: list[str] = []
        self.names: list[str] = []

    def walk(self, root: object) -> None:
        stack: list[tuple[object, int]] = [(root, 0)]
        while stack and self.nodes < MAX_NODES:
            value, depth = stack.pop()
            self.nodes += 1
            if depth > MAX_DEPTH:
                continue
            if isinstance(value, list):
                stack.extend((item, depth + 1) for item in reversed(value))
            elif isinstance(value, dict) and not _is_person(value):
                self._read(value)
                children = [
                    (child, depth + 1)
                    for key, child in value.items()
                    if key not in _SKIPPED_KEYS and isinstance(child, dict | list)
                ]
                stack.extend(reversed(children))

    def _read(self, node: dict[str, object]) -> None:
        self.emails.extend(_strings(node.get("email")))
        self.telephones.extend(_strings(node.get("telephone")))
        self.same_as.extend(_strings(node.get("sameAs")))
        for key in _NAME_KEYS:
            self.names.extend(_strings(node.get(key)))


def _is_person(node: dict[str, object]) -> bool:
    kind = node.get("@type")
    kinds = kind if isinstance(kind, list) else [kind]
    return any(isinstance(item, str) and item.rsplit("/", 1)[-1] == "Person" for item in kinds)


def _strings(value: object) -> Iterable[str]:
    if isinstance(value, str):
        return (value.strip(),) if value.strip() else ()
    if isinstance(value, list):
        return tuple(item.strip() for item in value if isinstance(item, str) and item.strip())
    return ()


def collect_jsonld(blocks: Iterable[str]) -> JsonLdValues:
    """Parse each JSON-LD block (failures ignored) and collect contact-related values."""
    collector = _Collector()
    for block in blocks:
        if len(block) > MAX_BLOCK_CHARS:
            continue
        try:
            data = json.loads(block)
        except (ValueError, RecursionError):  # malformed or absurdly nested remote JSON
            continue
        collector.walk(data)
    return JsonLdValues(
        emails=tuple(collector.emails),
        telephones=tuple(collector.telephones),
        same_as=tuple(collector.same_as),
        names=tuple(collector.names),
    )
