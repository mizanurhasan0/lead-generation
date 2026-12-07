"""Public-suffix helpers (04-enrich.md section 0)."""

import pytest

from leadatlas.enrich.extract.suffix import (
    is_public_suffix,
    registrable_domain,
    site_label,
    split_host,
    suffix_region,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://www.RahimMotors.com.bd/contact", "rahimmotors.com.bd"),
        ("shop.myshopify.com", "shop.myshopify.com"),
        ("name.wixsite.com/site", "name.wixsite.com"),
        ("rahim.com.", "rahim.com"),
        ("http://192.168.1.1/", None),
        ("co.uk", None),
        ("", None),
        ("a" * 300 + ".com", None),
    ],
)
def test_registrable_domain(value: str, expected: str | None) -> None:
    assert registrable_domain(value) == expected


def test_registrable_domain_refuses_a_malformed_url_like_the_canonical_one() -> None:
    """One implementation (W1-12): this wrapper never raises ``ValueError`` either."""
    assert registrable_domain("http://[::1") is None


def test_registrable_domain_delegates_to_the_fetch_implementation() -> None:
    """Same object, so no behaviour can drift between the two call sites."""
    from leadatlas.enrich.fetch import urls  # noqa: PLC0415 - the module under assertion

    assert registrable_domain is urls.registrable_domain


def test_site_label_suffix_and_region() -> None:
    assert site_label("rahimmotors.com.bd") == "rahimmotors"
    assert site_label("localhost") is None
    assert is_public_suffix("com.bd")
    assert not is_public_suffix("comtel")
    assert not is_public_suffix("")
    assert suffix_region("rahim.com.bd") == "BD"
    assert suffix_region("rahim.notatld") is None
    assert split_host("") == ("", "")
