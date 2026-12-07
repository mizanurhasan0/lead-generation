"""Social profile rules and extraction (04-enrich.md section 6.3)."""

import pytest

from leadatlas.domain import SocialPlatform
from leadatlas.enrich.extract import extract_socials, parse_social_url, platform_for_host
from leadatlas.enrich.extract.socials import is_vendor_handle
from leadatlas.enrich.extract.types import SocialSource
from tests.unit.enrich.extract.helpers import page

P = SocialPlatform

ACCEPT: dict[SocialPlatform, list[tuple[str, str]]] = {
    P.LINKEDIN: [
        (
            "https://www.linkedin.com/company/rahim-motors/",
            "https://www.linkedin.com/company/rahim-motors",
        ),
        (
            "https://bd.linkedin.com/company/Rahim-Motors/about",
            "https://www.linkedin.com/company/rahim-motors",
        ),
        ("https://linkedin.com/school/dhaka-uni", "https://www.linkedin.com/school/dhaka-uni"),
        (
            "https://linkedin.com/showcase/rahim-cars/posts/",
            "https://www.linkedin.com/showcase/rahim-cars",
        ),
    ],
    P.FACEBOOK: [
        ("https://www.facebook.com/RahimMotors/", "https://www.facebook.com/rahimmotors"),
        ("https://m.facebook.com/rahim.motors/about", "https://www.facebook.com/rahim.motors"),
        ("https://fb.com/rahimmotors", "https://www.facebook.com/rahimmotors"),
        ("https://de-de.facebook.com/rahimmotors", "https://www.facebook.com/rahimmotors"),
        (
            "https://facebook.com/profile.php?id=100063512345678",
            "https://www.facebook.com/profile.php?id=100063512345678",
        ),
        (
            "https://facebook.com/people/Rahim-Motors/100063512345678/",
            "https://www.facebook.com/profile.php?id=100063512345678",
        ),
        (
            "https://facebook.com/pages/Rahim-Motors/123456789",
            "https://www.facebook.com/profile.php?id=123456789",
        ),
        (
            "https://facebook.com/p/Rahim-Motors-100063512345678/",
            "https://www.facebook.com/p/rahim-motors-100063512345678",
        ),
        ("https://facebook.com/pg/rahimmotors/reviews", "https://www.facebook.com/rahimmotors"),
    ],
    P.INSTAGRAM: [
        ("https://instagram.com/rahim.motors/", "https://www.instagram.com/rahim.motors"),
        ("https://www.instagram.com/_u/rahim_motors", "https://www.instagram.com/rahim_motors"),
        ("https://instagr.am/rahimmotors/reels", "https://www.instagram.com/rahimmotors"),
    ],
    P.X: [
        ("https://twitter.com/RahimMotors", "https://x.com/rahimmotors"),
        ("https://mobile.twitter.com/rahim_bd/media", "https://x.com/rahim_bd"),
        ("https://twitter.com/#!/rahimmotors", "https://x.com/rahimmotors"),
        ("https://x.com/rahimmotors", "https://x.com/rahimmotors"),
    ],
    P.YOUTUBE: [
        ("https://www.youtube.com/@RahimMotors/videos", "https://www.youtube.com/@rahimmotors"),
        (
            "https://youtube.com/channel/UCabcdefghijklmnopqrstuv",
            "https://www.youtube.com/channel/UCabcdefghijklmnopqrstuv",
        ),
        ("https://youtube.com/c/RahimMotors", "https://www.youtube.com/c/rahimmotors"),
        (
            "https://m.youtube.com/user/rahimmotors/about",
            "https://www.youtube.com/user/rahimmotors",
        ),
    ],
    P.TIKTOK: [("https://www.tiktok.com/@rahim.motors", "https://www.tiktok.com/@rahim.motors")],
    P.PINTEREST: [
        ("https://pinterest.com/rahimmotors/", "https://www.pinterest.com/rahimmotors"),
        (
            "https://de.pinterest.com/rahim_motors/cars-board/",
            "https://www.pinterest.com/rahim_motors",
        ),
        ("https://www.pinterest.co.uk/rahimmotors", "https://www.pinterest.com/rahimmotors"),
    ],
    P.WHATSAPP: [
        ("https://wa.me/8801712345678", "https://wa.me/8801712345678"),
        (
            "https://api.whatsapp.com/send?phone=+8801712345678&text=hi",
            "https://wa.me/8801712345678",
        ),
        ("https://web.whatsapp.com/send?phone=008801712345678", "https://wa.me/8801712345678"),
        ("whatsapp://send?phone=8801712345678", "https://wa.me/8801712345678"),
        ("https://wa.me/message/ABCDEFGH12", "https://wa.me/message/ABCDEFGH12"),
    ],
    P.TELEGRAM: [
        ("https://t.me/rahimmotors", "https://t.me/rahimmotors"),
        ("https://telegram.me/s/rahim_motors", "https://t.me/rahim_motors"),
        ("https://telegram.dog/RahimMotors", "https://t.me/rahimmotors"),
    ],
    P.THREADS: [
        ("https://www.threads.net/@rahim.motors", "https://www.threads.com/@rahim.motors"),
        ("https://threads.com/@rahimmotors", "https://www.threads.com/@rahimmotors"),
    ],
    P.GITHUB: [
        ("https://github.com/rahim-motors", "https://github.com/rahim-motors"),
        ("https://github.com/orgs/rahim-motors/people", "https://github.com/rahim-motors"),
        ("https://github.com/rahim-motors/website/issues", "https://github.com/rahim-motors"),
    ],
}

REJECT: dict[SocialPlatform, list[str]] = {
    P.LINKEDIN: [
        "https://www.linkedin.com/in/john-doe",
        "https://linkedin.com/pub/john/1/2/3",
        "https://linkedin.com/sharing/share-offsite/?url=x",
        "https://linkedin.com/feed/",
        "https://linkedin.com/company/rahim/jobs/12345",
        "https://linkedin.com/company/",
        "https://linkedin.com/company/a b",
    ],
    P.FACEBOOK: [
        "https://www.facebook.com/sharer/sharer.php?u=x",
        "https://facebook.com/sharer.php",
        "https://facebook.com/events/123",
        "https://facebook.com/groups/abc",
        "https://facebook.com/hashtag/cars",
        "https://facebook.com/rahimmotors/posts/123",
        "https://facebook.com/story.php?id=1",
        "https://facebook.com/other.php",
        "https://facebook.com/abc",
        "https://facebook.com/.rahimmotors",
        "https://facebook.com/facebook",
        "https://facebook.com/profile.php?id=abc",
        "https://facebook.com/people/Rahim/abc",
        "https://facebook.com/",
        "https://fb.me/rahimmotors",
    ],
    P.INSTAGRAM: [
        "https://instagram.com/p/Cxyz123/",
        "https://instagram.com/reel/Cxyz/",
        "https://instagram.com/explore/tags/cars",
        "https://instagram.com/accounts/login",
        "https://instagram.com/rahim/p/123",
        "https://instagram.com/instagram",
        "https://instagram.com/rahim.",
        "https://instagram.com/",
    ],
    P.X: [
        "https://twitter.com/intent/tweet?text=x",
        "https://twitter.com/share",
        "https://x.com/rahim/status/123",
        "https://x.com/hashtag/cars",
        "https://x.com/i/flow/login",
        "https://x.com/a_handle_that_is_too_long",
        "https://twitter.com/twitter",
        "https://t.co/abc",
    ],
    P.YOUTUBE: [
        "https://youtube.com/watch?v=abc",
        "https://youtube.com/embed/abc",
        "https://youtube.com/playlist?list=1",
        "https://youtube.com/shorts/abc",
        "https://youtube.com/rahimmotors",
        "https://youtube.com/@ab",
        "https://youtube.com/channel/notachannelid",
        "https://youtube.com/@rahim/community/extra",
        "https://youtu.be/abc",
        "https://youtube.com/@youtube",
    ],
    P.TIKTOK: [
        "https://tiktok.com/rahim",
        "https://tiktok.com/@rahim/video/123",
        "https://vm.tiktok.com/abc",
        "https://tiktok.com/@a",
    ],
    P.PINTEREST: [
        "https://pinterest.com/pin/123",
        "https://pinterest.com/search/pins/?q=x",
        "https://pinterest.com/ab",
        "https://pin.it/abc",
        "https://pinterest.com/pinterest",
    ],
    P.WHATSAPP: [
        "https://chat.whatsapp.com/AbCdEf",
        "https://whatsapp.com/channel/123",
        "https://wa.me/qr/ABCDEFGH",
        "https://wa.me/123",
        "https://wa.me/99999999999",
        "https://wa.me/message/abc",
        "https://api.whatsapp.com/send?text=hi",
    ],
    P.TELEGRAM: [
        "https://t.me/joinchat/abc",
        "https://t.me/+AbCdEf",
        "https://t.me/rahimmotors/123",
        "https://t.me/share/url?url=x",
        "https://t.me/abc",
        "https://t.me/1rahim",
    ],
    P.THREADS: [
        "https://threads.net/rahim",
        "https://threads.net/@rahim/post/123",
        "https://threads.com/@threads",
    ],
    P.GITHUB: [
        "https://github.com/login",
        "https://github.com/features",
        "https://github.com/rahim--motors",
        "https://github.com/rahim-",
        "https://github.com/",
        "https://github.com/github",
    ],
}


@pytest.mark.parametrize(
    ("platform", "url", "canonical"),
    [(platform, url, canonical) for platform, cases in ACCEPT.items() for url, canonical in cases],
)
def test_social_accept(platform: SocialPlatform, url: str, canonical: str) -> None:
    match = parse_social_url(url)
    assert match is not None
    assert (match.platform, match.url) == (platform, canonical)


@pytest.mark.parametrize("url", [url for cases in REJECT.values() for url in cases])
def test_social_reject(url: str) -> None:
    assert parse_social_url(url) is None


def test_every_platform_has_accept_and_reject_cases() -> None:
    assert set(ACCEPT) == set(SocialPlatform) == set(REJECT)


def test_youtube_channel_id_keeps_case_and_handles_lower() -> None:
    match = parse_social_url("https://youtube.com/channel/UCAbCdEfGhIjKlMnOpQrStUv")
    assert match is not None
    assert match.handle == "UCAbCdEfGhIjKlMnOpQrStUv"


def test_social_unwrap_redirectors() -> None:
    wrapped = "https://l.facebook.com/l.php?u=https%3A%2F%2Fwww.instagram.com%2Frahimmotors%2F"
    assert parse_social_url(wrapped) is not None
    google = "https://www.google.com/url?q=https://twitter.com/rahimmotors&sa=D"
    match = parse_social_url(google)
    assert match is not None
    assert match.url == "https://x.com/rahimmotors"
    youtube = "https://www.youtube.com/redirect?q=https%3A%2F%2Ft.me%2Frahimmotors"
    assert parse_social_url(youtube) is not None
    insta = "https://l.instagram.com/?u=https%3A%2F%2Ffacebook.com%2Frahimmotors"
    assert parse_social_url(insta) is not None
    triple = "https://www.google.com/url?q=" + "https://www.google.com/url?q=" * 2 + "x"
    assert parse_social_url(triple) is None


def test_no_personal_linkedin() -> None:
    body = '<a href="https://www.linkedin.com/in/rahim">me</a>'
    assert extract_socials(page(body)) == ()


def test_social_relative_and_malformed_urls() -> None:
    assert parse_social_url("/about") is None
    assert parse_social_url("https://[::1") is None
    assert parse_social_url("") is None
    assert parse_social_url("mailto:x@y.com") is None
    assert parse_social_url("https://example.com/rahim") is None
    assert parse_social_url("x" * 3000) is None


def test_platform_for_host() -> None:
    assert platform_for_host("www.Facebook.com") is SocialPlatform.FACEBOOK
    assert platform_for_host("uk.linkedin.com") is SocialPlatform.LINKEDIN
    assert platform_for_host("pinterest.de") is SocialPlatform.PINTEREST
    assert platform_for_host("chat.whatsapp.com") is SocialPlatform.WHATSAPP
    assert platform_for_host("pinterest.xyz") is None
    assert platform_for_host("rahimmotors.com") is None


def test_vendor_handles() -> None:
    assert is_vendor_handle("wix", "rahimmotors")
    assert is_vendor_handle("word.press", "rahimmotors")
    assert not is_vendor_handle("wix", "wixcafe")
    assert not is_vendor_handle("rahimmotors", "rahimmotors")
    assert is_vendor_handle("google", None)


def test_social_unwrap_and_vendor_handles_in_page() -> None:
    body = (
        '<footer><a href="https://www.facebook.com/wix">Made with Wix</a>'
        '<a href="https://www.instagram.com/rahimmotors">ig</a></footer>'
        '<a href="https://l.facebook.com/l.php?u=https%3A%2F%2Ft.me%2Frahimmotors">tg</a>'
    )
    found = {(c.platform, c.source) for c in extract_socials(page(body))}
    assert (SocialPlatform.FACEBOOK, SocialSource.ANCHOR) not in found
    assert (SocialPlatform.INSTAGRAM, SocialSource.ANCHOR) in found
    assert (SocialPlatform.TELEGRAM, SocialSource.ANCHOR) in found


def test_social_sources_jsonld_meta_raw() -> None:
    head = (
        '<meta name="twitter:site" content="@RahimMotors">'
        '<link rel="me" href="https://www.instagram.com/rahimmotors">'
        '<link rel="me" href="https://github.com/rahim">'
        '<script type="application/ld+json">{"@type": "Organization", "sameAs": '
        '["https://www.facebook.com/rahimmotors", "https://github.com/rahim"]}</script>'
    )
    body = (
        '<script>var cfg = {"yt": "https:\\/\\/www.youtube.com\\/@rahimmotors",'
        ' "tt": "https://www.tiktok.com/@rahimmotors&quot;"}</script>'
    )
    found = {(c.platform, c.source): c for c in extract_socials(page(body, head=head))}
    assert (SocialPlatform.X, SocialSource.META) in found
    assert (SocialPlatform.INSTAGRAM, SocialSource.META) in found
    assert (SocialPlatform.FACEBOOK, SocialSource.JSONLD) in found
    assert found[(SocialPlatform.FACEBOOK, SocialSource.JSONLD)].evidence.in_structured
    assert (SocialPlatform.YOUTUBE, SocialSource.RAW_HTML) in found
    assert (SocialPlatform.TIKTOK, SocialSource.RAW_HTML) in found
    assert not any(platform is SocialPlatform.GITHUB for platform, _ in found)


def test_raw_urls_longer_than_200_chars_are_ignored() -> None:
    long_url = "https://www.facebook.com/rahimmotors?" + "a" * 200
    assert extract_socials(page(f"<script>var u='{long_url}'</script>")) == ()


def test_anchor_evidence_flags() -> None:
    body = (
        '<footer><p>Website by <a href="https://www.instagram.com/pixelstudio">PS</a></p></footer>'
    )
    (candidate,) = [c for c in extract_socials(page(body)) if c.source is SocialSource.ANCHOR]
    assert candidate.evidence.from_href
    assert candidate.evidence.in_footer
    assert candidate.evidence.in_credit
