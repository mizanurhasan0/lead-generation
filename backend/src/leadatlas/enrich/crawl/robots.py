"""robots.txt parsing and matching, RFC 9309 semantics (04-enrich.md section 4.10). Pure."""

import re
from dataclasses import dataclass, field
from urllib.parse import unquote

MAX_LINE_CHARS = 2_000
ROBOTS_PATH = "/robots.txt"
_PRODUCT = re.compile(r"([A-Za-z][A-Za-z0-9_-]*)/[A-Za-z0-9._-]+")
_BROWSER_TOKENS = frozenset({"mozilla", "applewebkit", "chrome", "safari", "gecko", "firefox"})


def product_token(user_agent: str) -> str:
    """Return the lower-case product token of our user agent (``leadatlas``)."""
    names = [m.group(1).lower() for m in _PRODUCT.finditer(user_agent)]
    own = [n for n in names if n not in _BROWSER_TOKENS]
    if own:
        return own[-1]
    return names[-1] if names else user_agent.strip().lower()


@dataclass(frozen=True, slots=True)
class Rule:
    """One ``Allow`` or ``Disallow`` line."""

    allow: bool
    pattern: str


@dataclass(frozen=True, slots=True)
class RobotsRules:
    """The rules that apply to us for one origin."""

    rules: tuple[Rule, ...] = ()
    disallow_all: bool = False

    def allows(self, target: str) -> bool:
        """Return whether ``target`` (path plus query) may be fetched."""
        if self.disallow_all:
            return False
        path = unquote(target or "/")
        if path == ROBOTS_PATH:
            return True
        best: Rule | None = None
        for rule in self.rules:
            if not _matches(rule.pattern, path):
                continue
            if (
                best is None
                or len(rule.pattern) > len(best.pattern)
                or (len(rule.pattern) == len(best.pattern) and rule.allow and not best.allow)
            ):
                best = rule
        return best is None or best.allow


ALLOW_ALL = RobotsRules()
DISALLOW_ALL = RobotsRules(disallow_all=True)


@dataclass(slots=True)
class _Group:
    agents: list[str] = field(default_factory=list)
    rules: list[Rule] = field(default_factory=list)


def _groups(text: str) -> list[_Group]:
    groups: list[_Group] = []
    current: _Group | None = None
    for raw in text.splitlines():
        if len(raw) > MAX_LINE_CHARS:
            continue
        line = raw.split("#", 1)[0].strip()
        name, sep, value = line.partition(":")
        if not sep:
            continue
        key, value = name.strip().lower(), value.strip()
        if key == "user-agent":
            if current is None or current.rules:
                current = _Group()
                groups.append(current)
            current.agents.append(value.split("/", 1)[0].strip().lower())
        elif key in {"allow", "disallow"} and current is not None and value:
            # an empty Disallow allows everything; an empty Allow says nothing
            current.rules.append(Rule(key == "allow", unquote(value)))
    return groups


def parse_robots(text: str, token: str) -> RobotsRules:
    """Return the rules of the group for ``token``, else the ``*`` group, else no rules."""
    groups = _groups(text)
    for wanted in (token.lower(), "*"):
        rules = [r for g in groups if wanted in g.agents for r in g.rules]
        if any(wanted in g.agents for g in groups):
            return RobotsRules(tuple(rules))
    return ALLOW_ALL


def _matches(pattern: str, path: str) -> bool:
    """Match a robots pattern (``*`` any run, trailing ``$`` end anchor) against a path prefix."""
    anchored = pattern.endswith("$")
    parts = (pattern[:-1] if anchored else pattern).split("*")
    if not path.startswith(parts[0]):
        return False
    pos = len(parts[0])
    if len(parts) == 1:
        return not anchored or pos == len(path)
    for middle in parts[1:-1]:
        found = path.find(middle, pos)
        if found < 0:
            return False
        pos = found + len(middle)
    last = parts[-1]
    if anchored:
        return path.endswith(last) and len(path) - len(last) >= pos
    return path.find(last, pos) >= 0
