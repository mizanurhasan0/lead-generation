"""Bot-wall and client-rendered page detection (04-enrich.md section 2)."""

import pytest

from leadatlas.domain import FailureCause
from leadatlas.enrich.fetch.botwall import BotWall, detect_bot_wall, detect_csr
from leadatlas.enrich.fetch.htmlinfo import scan_html
from tests.unit.enrich.fetch.helpers import fixture_text

WALLS = [
    ("wall_cloudflare.html", "cloudflare"),
    ("wall_perimeterx.html", "perimeterx"),
    ("wall_incapsula.html", "incapsula"),
    ("wall_akamai.html", "akamai"),
    ("wall_datadome.html", "datadome"),
]


@pytest.mark.parametrize(("name", "vendor"), WALLS)
@pytest.mark.parametrize("status", [200, 403, 503])
def test_bot_wall_per_vendor(name: str, vendor: str, status: int) -> None:
    wall = detect_bot_wall(status, {}, fixture_text(name))
    assert wall == BotWall(vendor, FailureCause.BOT_WALL, f"blocked: {vendor} challenge")


def test_small_page_guard() -> None:
    page = fixture_text("not_wall_turnstile_form.html")
    assert detect_bot_wall(200, {"server": "cloudflare"}, page) is None
    big = "<html><body>" + "<p>a normal article about Cloudflare cf-turnstile</p>" * 1200
    big += "_cf_chl_opt challenges.cloudflare.com</body></html>"
    assert len(big) >= 50_000
    assert detect_bot_wall(200, {}, big) is None
    one_strong = "<html><body>px-captcha</body></html>"
    assert detect_bot_wall(200, {}, one_strong) is None
    three_weak = "<html><body>g-recaptcha h-captcha Pardon Our Interruption</body></html>"
    assert detect_bot_wall(200, {}, three_weak) == BotWall(
        "generic", FailureCause.CAPTCHA, "blocked: generic challenge"
    )
    two_weak = "<html><body>Ray ID: x Sorry, you have been blocked</body></html>"
    assert detect_bot_wall(200, {}, two_weak) is None


def test_403_429_503_rules() -> None:
    assert detect_bot_wall(429, {}, "") == BotWall(
        "http", FailureCause.HTTP_429, "blocked: http 429"
    )
    assert detect_bot_wall(403, {}, "<h1>Forbidden</h1>") == BotWall(
        "http", FailureCause.HTTP_403, "blocked: http 403"
    )
    # A 403 with one vendor marker is that vendor's wall; generic markers do not count.
    assert detect_bot_wall(403, {"server": "AkamaiGHost"}, "")
    akamai = detect_bot_wall(403, {"server": "AkamaiGHost"}, "")
    assert akamai is not None
    assert akamai.vendor == "akamai"
    generic_only = detect_bot_wall(403, {}, "<title>captcha</title>")
    assert generic_only is not None
    assert generic_only.cause is FailureCause.HTTP_403
    assert detect_bot_wall(503, {}, "<h1>Service unavailable</h1>") is None
    assert detect_bot_wall(503, {}, "Ray ID: 1 cf-turnstile") is not None
    assert detect_bot_wall(503, {}, "Ray ID: 1") is None
    header_wall = detect_bot_wall(200, {"CF-Mitigated": "challenge"}, "<p>big page</p>" * 9000)
    assert header_wall == BotWall(
        "cloudflare", FailureCause.BOT_WALL, "blocked: cloudflare challenge"
    )
    incapsula = detect_bot_wall(503, {"x-cdn": "Imperva", "x-iinfo": "1-2-3"}, "")
    assert incapsula is not None
    assert incapsula.vendor == "incapsula"
    assert detect_bot_wall(None, {"x-datadome": "1"}, "DataDome is protecting") is None


def test_vendor_tie_uses_table_order() -> None:
    html = "<html><body>_cf_chl_opt px-captcha</body></html>"
    wall = detect_bot_wall(200, {}, html)
    assert wall is not None
    assert wall.vendor == "cloudflare"


def _csr(name: str) -> str | None:
    html = fixture_text(name)
    return detect_csr(html, scan_html(html))


def test_csr_reasons() -> None:
    assert _csr("csr_shell/home.html") == "shell"
    assert _csr("csr_noscript/home.html") == "noscript"
    assert _csr("csr_empty/home.html") == "empty"
    assert _csr("plain/home.html") is None
    assert _csr("csr_shell/home.rendered.html") is None
    assert detect_csr("", scan_html("")) == "empty"
    scripted = "<html><body><script src=a.js></script><a href=/x>x</a></body></html>" * 3
    assert detect_csr(scripted, scan_html(scripted)) == "empty"
    thin_but_linked = (
        "<html><body>"
        + "".join(f"<a href='/p{i}'>p</a>" for i in range(6))
        + "x" * 600
        + "</body></html>"
    )
    assert detect_csr(thin_but_linked, scan_html(thin_but_linked)) is None
