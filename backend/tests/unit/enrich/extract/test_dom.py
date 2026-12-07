"""``parse_page``: flattenings, regions, hidden content and JSON-LD (04 sections 0 and 6)."""

import json

from leadatlas.enrich.extract import parse_page
from leadatlas.enrich.extract.jsonld import MAX_BLOCK_CHARS, collect_jsonld
from tests.unit.enrich.extract.helpers import page


def test_flattenings_and_regions() -> None:
    body = (
        "<nav class='main-menu'><a href='/c'>Contact</a></nav>"
        "<p>Mail: <span>info</span><span>@x.com</span><br>next</p>"
        "<div id='site-footer'>Foot <b>bold</b></div>"
        "<div role='contentinfo'>Info</div><footer>Bottom</footer>"
    )
    parsed = parse_page(page(body))
    assert parsed.spaced_main == "Contact Mail: info @x.com next"
    assert parsed.joined_main == "Contact\nMail: info@x.com\nnext"
    assert parsed.spaced_footer == "Foot bold Info Bottom"
    assert parsed.anchors[0].in_nav
    assert not parsed.anchors[0].in_footer


def test_hidden_and_skipped_content() -> None:
    body = (
        "<p>shown</p><p hidden>h1</p><p style='visibility: hidden'>h2</p>"
        "<p style='DISPLAY:none'>h3</p><script>s</script><style>c</style>"
        "<noscript>n</noscript><template>t</template><textarea>a</textarea>"
        "<select><option>o</option></select><svg><text>v</text></svg><!-- comment -->"
    )
    assert parse_page(page(body)).visible_text == "shown"


def test_head_values() -> None:
    head = (
        "<title>  Rahim   Motors </title><meta name='Description' content=' Cars '>"
        "<meta http-equiv='refresh' content='0;url=/x'><base href='/base/'>"
        "<link rel='Me Author' href='https://x.com/rahim'>"
    )
    parsed = parse_page(page("<p>x</p>", head=head))
    assert parsed.title == "Rahim Motors"
    assert parsed.meta_content("description") == "Cars"
    assert parsed.meta_content("missing") is None
    assert parsed.meta[1].http_equiv == "refresh"
    assert parsed.base_href == "/base/"
    assert parsed.links[0].rel == ("me", "author")


def test_anchor_text_context_and_download() -> None:
    body = "<div>Website by <a href='/p' download>Pixel <b>Studio</b></a></div><area href='/m'>"
    parsed = parse_page(page(body))
    first, second = parsed.anchors
    assert first.text == "Pixel Studio"
    assert first.context == "Website by Pixel Studio"
    assert first.download
    assert second.tag == "area"


def test_marked_elements() -> None:
    body = "<p>x <span itemprop='telephone' data-email='a@b.com'>030 123</span></p>"
    (element,) = parse_page(page(body)).elements
    assert element.attr("itemprop") == "telephone"
    assert element.attr("missing") is None
    assert element.text == "030 123"


def test_nul_and_empty_documents() -> None:
    assert parse_page(page("a\x00b")).visible_text == "ab"
    assert parse_page(page("")).visible_text == ""


def test_jsonld_walk() -> None:
    data = {
        "@graph": [
            {
                "@type": "Organization",
                "name": "Rahim",
                "legalName": "Rahim Ltd",
                "email": "a@x.com",
                "telephone": ["+1 1", 5],
                "sameAs": "https://fb.com/x",
                "contactPoint": [{"email": "cp@x.com"}],
                "review": {"author": {"email": "rev@x.com"}},
                "author": {"email": "au@x.com"},
            },
            {"@type": ["Thing", "https://schema.org/Person"], "email": "person@x.com"},
        ]
    }
    values = collect_jsonld([json.dumps(data), "not json", "[" * 5000, "x" * (MAX_BLOCK_CHARS + 1)])
    assert values.emails == ("a@x.com", "cp@x.com")
    assert values.telephones == ("+1 1",)
    assert values.same_as == ("https://fb.com/x",)
    assert values.names == ("Rahim", "Rahim Ltd")


def test_jsonld_depth_and_node_limits() -> None:
    deep: dict[str, object] = {"email": "deep@x.com"}
    for _ in range(20):
        deep = {"child": deep}
    assert collect_jsonld([json.dumps(deep)]).emails == ()
    wide = [{"email": f"u{i}@x.com"} for i in range(6000)]
    assert len(collect_jsonld([json.dumps(wide)]).emails) < 5000
