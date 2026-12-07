"""URL normalisation rules (04-enrich.md section 1.1) and registrable domains (section 0)."""

import pytest

from leadatlas.domain import FetchStatus
from leadatlas.enrich.fetch.urls import (
    NormalisedUrl,
    UrlRejected,
    host_of,
    normalise_url,
    public_suffix,
    registrable_domain,
    site_key_host,
    site_label,
)

PORTS = frozenset({80, 443, 8080, 8443})


def _ok(raw: str) -> NormalisedUrl:
    result = normalise_url(raw, PORTS)
    assert isinstance(result, NormalisedUrl), result
    return result


def _rejected(raw: str) -> UrlRejected:
    result = normalise_url(raw, PORTS)
    assert isinstance(result, UrlRejected), result
    return result


@pytest.mark.parametrize(
    ("raw", "status", "error"),
    [
        ("", FetchStatus.ERROR, "url: invalid"),
        ("   ", FetchStatus.ERROR, "url: invalid"),
        ("https://a.com/" + "x" * 2_100, FetchStatus.ERROR, "url: invalid"),
        ("https://a.com/a b", FetchStatus.ERROR, "url: invalid"),
        ("https://a.com/a\\b", FetchStatus.ERROR, "url: invalid"),
        ("https://a.com/\x01", FetchStatus.ERROR, "url: invalid"),
        ("https://a.com:99999/", FetchStatus.ERROR, "url: invalid"),
        ("ftp://a.com/", FetchStatus.UNSAFE_TARGET, "unsafe: scheme"),
        ("file:///etc/passwd", FetchStatus.UNSAFE_TARGET, "unsafe: scheme"),
        ("https://user@a.com/", FetchStatus.UNSAFE_TARGET, "unsafe: userinfo"),
        ("https://user:pw@a.com/", FetchStatus.UNSAFE_TARGET, "unsafe: userinfo"),
        ("https://intranet/", FetchStatus.UNSAFE_TARGET, "unsafe: host"),
        ("http://2130706433/", FetchStatus.UNSAFE_TARGET, "unsafe: host"),
        ("http://0x7f.1/", FetchStatus.UNSAFE_TARGET, "unsafe: host"),
        ("http://127.1/", FetchStatus.UNSAFE_TARGET, "unsafe: host"),
        ("http://a_b.com/", FetchStatus.UNSAFE_TARGET, "unsafe: host"),
        ("http://-a.com/", FetchStatus.UNSAFE_TARGET, "unsafe: host"),
        ("http://" + "a" * 64 + ".com/", FetchStatus.UNSAFE_TARGET, "unsafe: host"),
        ("http://[fe80::1%25eth0]/", FetchStatus.UNSAFE_TARGET, "unsafe: host"),
        ("http://[zzzz::1]/", FetchStatus.ERROR, "url: invalid"),
        ("http://localhost/", FetchStatus.UNSAFE_TARGET, "unsafe: host"),
        ("http://a.localhost/", FetchStatus.UNSAFE_TARGET, "unsafe: host"),
        ("http://printer.local/", FetchStatus.UNSAFE_TARGET, "unsafe: host"),
        ("http://db.internal/", FetchStatus.UNSAFE_TARGET, "unsafe: host"),
        ("http://router.home.arpa/", FetchStatus.UNSAFE_TARGET, "unsafe: host"),
        ("http://x.onion/", FetchStatus.UNSAFE_TARGET, "unsafe: host"),
        ("http://shop.test/", FetchStatus.UNSAFE_TARGET, "unsafe: host"),
        ("http://a.example/", FetchStatus.UNSAFE_TARGET, "unsafe: host"),
        ("http://a.com:22/", FetchStatus.UNSAFE_TARGET, "unsafe: port"),
        ("http://a.com:6379/", FetchStatus.UNSAFE_TARGET, "unsafe: port"),
        ("http://\u2024\u2024.com/", FetchStatus.ERROR, "url: bad host"),
    ],
)
def test_normalise_url_rules(raw: str, status: FetchStatus, error: str) -> None:
    rejected = _rejected(raw)
    assert (rejected.status, rejected.error) == (status, error)


def test_normalise_url_accepts_and_canonicalises() -> None:
    url = _ok("  WWW.Example.COM.:443/a/b?q=1&utm_source=x#frag ")
    assert url.url == "https://www.example.com/a/b?q=1&utm_source=x"
    assert (url.scheme, url.host, url.port, url.is_ip) == ("https", "www.example.com", 443, False)
    assert _ok("example.com").url == "https://example.com/"
    assert _ok("http://example.com:8080").url == "http://example.com:8080/"
    assert _ok("http://example.com:443").authority == "example.com:443"
    assert _ok("https://bücher.de/").host == "xn--bcher-kva.de"
    assert _ok("http://93.184.216.34/x").is_ip
    v6 = _ok("http://[2606:4700::1]:8080/")
    assert v6.authority == "[2606:4700::1]:8080"
    assert v6.origin == "http://[2606:4700::1]:8080"
    assert _ok("https://a.com/p?x=1").target == "/p?x=1"
    assert _rejected("http://x.com:22/").reason == "port"


def test_registrable_domain() -> None:
    assert registrable_domain("https://a.b.rahimmotors.com.bd/x") == "rahimmotors.com.bd"
    assert registrable_domain("WWW.Example.COM") == "example.com"
    assert registrable_domain("shop.myshopify.com") == "shop.myshopify.com"
    assert registrable_domain("name.wixsite.com") == "name.wixsite.com"
    assert registrable_domain("93.184.216.34") is None
    assert registrable_domain("com.bd") is None
    assert registrable_domain("") is None
    assert registrable_domain("http://[::1") is None
    assert public_suffix("https://x.co.uk/") == "co.uk"
    assert public_suffix("") is None
    assert site_label("rahimmotors.com.bd") == "rahimmotors"
    assert site_key_host("93.184.216.34") == "93.184.216.34"
    assert host_of("https://A.com./x") == "a.com"


def test_registrable_domain_caps_the_host_length() -> None:
    """A host longer than 253 characters is no DNS name; the cap moved here from ``extract``."""
    assert registrable_domain("a" * 249 + ".com") == "a" * 249 + ".com"
    assert registrable_domain("a" * 250 + ".com") is None
    assert registrable_domain("https://" + "ab." * 84 + "com/") is None
