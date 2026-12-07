# ruff: noqa: ARG002, E501 - fakes mirror real signatures; long rows in fmt-skipped test tables
"""robots.txt rules and the per-crawl gate (04-enrich.md section 4.10)."""

from datetime import UTC, datetime

from leadatlas.domain import FetchStatus, Settings
from leadatlas.enrich.crawl.robots import ALLOW_ALL, parse_robots, product_token
from leadatlas.enrich.crawl.robots_gate import RobotsGate
from tests.unit.enrich.crawl.helpers import SiteFetcher, failed, page

ROBOTS = """
# comment
User-agent: Googlebot
Disallow: /

User-agent: LeadAtlas/1.0
User-agent: otherbot
Disallow: /private
Allow: /private/contact
Disallow: /*.php$
Disallow: /search*q=
Allow: /tie
Disallow: /tie
Disallow:
Crawl-delay: 10

User-agent: *
Disallow: /everything-for-others
"""


def test_robots_rules() -> None:
    assert product_token("Mozilla/5.0 (compatible; LeadAtlas/0.1.0)") == "leadatlas"
    assert product_token("Mozilla/5.0") == "mozilla"
    assert product_token("plainbot") == "plainbot"
    rules = parse_robots(ROBOTS, "leadatlas")
    assert not rules.allows("/private/team")
    assert rules.allows("/private/contact-us")  # longest match wins
    assert rules.allows("/tie")  # Allow wins a tie
    assert not rules.allows("/index.php")
    assert rules.allows("/index.php?x=1")  # "$" anchors the end
    assert not rules.allows("/search/results?q=cake")
    assert rules.allows("/search/results")
    assert rules.allows("/everything-for-others")  # our group, not "*"
    assert rules.allows("/robots.txt")
    assert rules.allows("")
    star = parse_robots(ROBOTS, "unknownbot")
    assert not star.allows("/everything-for-others")
    assert star.allows("/private")
    assert parse_robots("User-agent: googlebot\nDisallow: /", "leadatlas") == ALLOW_ALL
    assert parse_robots("Disallow: /x\n" + "y" * 2_100 + "\nnot a rule", "leadatlas") == ALLOW_ALL
    wild = parse_robots("User-agent: *\nDisallow: /a*b*c\nDisallow: /exact$", "x")
    assert not wild.allows("/a1b2c3")
    assert wild.allows("/a1c2b")
    assert not wild.allows("/exact")
    assert wild.allows("/exactly")
    assert not parse_robots("User-agent: *\nDisallow: /*c$", "x").allows("/abc")
    assert parse_robots("User-agent: *\nDisallow: /*c$", "x").allows("/abcd")
    assert not parse_robots("User-agent: *\nDisallow: /caf%C3%A9", "x").allows("/café")


class _Clock:
    def now(self) -> datetime:
        return datetime(2026, 1, 1, tzinfo=UTC)

    async def sleep(self, seconds: float) -> None:
        return None


async def test_robots_gate_outcomes() -> None:
    origin = "https://shop.example-cafe.com"
    fetcher = SiteFetcher({}, robots={
        f"{origin}/robots.txt": page("r", "User-agent: *\nDisallow: /no"),
        "https://down.example-cafe.com/robots.txt": failed("r", FetchStatus.ERROR, "http: 503", 503),
        "https://slow.example-cafe.com/robots.txt": failed("r", FetchStatus.TIMEOUT, "timeout: total"),
        "https://html.example-cafe.com/robots.txt": failed("r", FetchStatus.NON_HTML, "non_html: text/html", 200),
    })  # fmt: skip
    gate = RobotsGate(Settings(), fetcher, lambda: 30.0)
    assert await gate.allowed(f"{origin}/yes")
    assert not await gate.allowed(f"{origin}/no/x")
    assert fetcher.text_calls == [f"{origin}/robots.txt"]  # cached per origin
    assert await gate.allowed("https://gone.example-cafe.com/")  # 404 allows all
    assert not await gate.allowed("https://down.example-cafe.com/")  # 5xx disallows the origin
    assert not await gate.allowed("https://slow.example-cafe.com/")
    assert gate.fetches == 4
    assert not await gate.allowed("https://html.example-cafe.com/")  # over the cap: closed
    assert await gate.allowed("ftp://bad/")  # unusable URLs are left to the fetcher

    off = RobotsGate(Settings(crawl_respect_robots=False), fetcher, lambda: 30.0)
    assert await off.allowed("https://down.example-cafe.com/")
    assert len(fetcher.text_calls) == 4
    unset = RobotsGate(Settings(), None, lambda: 30.0)
    assert not await unset.allowed("https://x.example-cafe.com/")

    lenient = SiteFetcher({}, robots={
        "https://html.example-cafe.com/robots.txt": failed("r", FetchStatus.NON_HTML, "non_html: text/html", 200),
    })  # fmt: skip
    assert await RobotsGate(Settings(), lenient, lambda: 30.0).allowed(
        "https://html.example-cafe.com/"
    )
