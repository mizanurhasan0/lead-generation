# ruff: noqa: E501 - long rows in fmt-skipped test tables
"""Charset decoding order (04 section 1.6) and the crawl-policy page scan."""

import codecs
import json
import time

from leadatlas.enrich.fetch.decode import (
    charset_from_header,
    charset_from_meta,
    cut_at_last_tag_end,
    decode_html,
    is_html_type,
    media_type,
    sniff_html,
)
from leadatlas.enrich.fetch.htmlinfo import MAX_SCAN_CHARS, MAX_TAGS, scan_html
from tests.unit.enrich.fetch.helpers import fixture_bytes, fixture_text

EXPECTED = "Café Müller"


def test_decode_order() -> None:
    utf8 = fixture_bytes("charset/utf8_with_latin1_header.bin")
    # strict UTF-8 wins over a wrong ISO-8859-1 header
    assert EXPECTED in decode_html(utf8, "text/html; charset=ISO-8859-1")
    cp1252 = fixture_bytes("charset/cp1252.bin")
    # the header is used when the body is not UTF-8; latin-1 labels read as windows-1252
    assert "\u2013 € 3,50" in decode_html(cp1252, "text/html; charset=iso-8859-1")
    # meta charset when the header has none
    meta = b'<html><head><meta charset="windows-1251"></head><body>\xcf\xf0\xe8\xe2\xe5\xf2</body>'
    assert "Привет" in decode_html(meta, "text/html")
    # BOMs first
    assert decode_html(codecs.BOM_UTF16_LE + "hé".encode("utf-16-le"), None) == "hé"
    assert decode_html(codecs.BOM_UTF16_BE + "hé".encode("utf-16-be"), None) == "hé"
    assert decode_html(codecs.BOM_UTF8 + "hé".encode(), "text/html; charset=latin1") == "hé"
    # charset-normalizer guess, then the windows-1252 fallback; NULs removed; never raises
    guessed = decode_html(("Grüße aus Köln, schöne Straße " * 20).encode("cp1252"), None)
    assert "Köln" in guessed
    assert decode_html(b"\x00ab\xff\x00", "text/html; charset=no-such-codec") == "abÿ"
    assert EXPECTED in decode_html(cp1252, None)


def test_decode_helpers() -> None:
    assert charset_from_header(None) is None
    assert charset_from_header("text/html") is None
    assert charset_from_header("text/html; charset=bogus") is None
    assert charset_from_header('text/html; charset="UTF-8"') == "utf-8"
    assert (
        charset_from_meta(
            b'<meta http-equiv="Content-Type" content="text/html; charset=Shift_JIS">'
        )
        == "shift_jis"
    )
    assert charset_from_meta(b"<p>none</p>") is None
    assert media_type(None) is None
    assert media_type(" ; x") is None
    assert is_html_type("Text/HTML; charset=utf-8")
    assert not is_html_type("text/plain")
    assert sniff_html(b"\xef\xbb\xbf\n <HTML>")
    assert sniff_html(b"<head>")
    assert not sniff_html(b"%PDF")
    assert cut_at_last_tag_end("<p>a</p><p>b") == "<p>a</p><p>"
    assert cut_at_last_tag_end("no tags") == ""


def test_scan_regions_text_and_meta() -> None:
    info = scan_html(fixture_text("plain/home.html"))
    assert info.title == "Brightside Bakery | Fresh bread in Austin"
    assert info.meta["description"].startswith("Family bakery")
    assert info.meta["og:site_name"] == "Brightside Bakery"
    nav = [a.href for a in info.anchors if a.in_nav]
    footer = [a.href for a in info.anchors if a.in_footer]
    assert nav == ["/", "/menu", "/about-us", "/contact"]
    assert "mailto:hello@brightsidebakery.com" in footer
    assert "/privacy-policy" in footer
    assert info.tel_hrefs == ["+15125550142"]
    assert "Brightside Bakery, 1200 E 6th St" in info.text
    assert "Fresh bread in Austin" not in info.text


def test_scan_hidden_jsonld_frames_and_refresh() -> None:
    html = """<html><head><title>T</title>
    <base href="https://x.com/sub/">
    <meta http-equiv="refresh" content="0; url=/next">
    <script type="application/ld+json">{"@graph":[{"@type":"Organization","name":"Acme",
      "alternateName":["Acme Co","ACME"],"telephone":"+1 512","review":{"name":"skip"},
      "contactPoint":{"telephone":"+2 999"}},{"@type":["Person"],"name":"Jane"}]}</script>
    <script type="application/ld+json">{broken</script>
    </head><body>
    <div hidden>secret</div><p style="DISPLAY: none">gone</p><span style="visibility:hidden">x</span>
    <noscript>Please enable JavaScript</noscript><template>tpl</template>
    <iframe src="/frame"></iframe><frameset><frame src="/f1"></frameset>
    <map><area href="/area" alt="a"></map>
    <a href="/dl" download>file</a><a href="/open">unclosed
    <br/><img src="x.png"/>visible
    </body></html>"""
    info = scan_html(html)
    assert info.base_href == "https://x.com/sub/"
    assert info.refresh == "0; url=/next"
    assert info.jsonld_names == ["Acme", "Acme Co", "ACME"]
    assert info.jsonld_phones == ["+1 512", "+2 999"]
    assert "secret" not in info.text
    assert "gone" not in info.text
    assert "tpl" not in info.text
    assert "Please enable JavaScript" not in info.text
    assert info.noscript_text == "Please enable JavaScript"
    assert info.iframes == ["/frame"]
    assert info.frames == ["/f1"]
    hrefs = {a.href: a for a in info.anchors}
    assert hrefs["/dl"].download
    assert hrefs["/area"].label == ""
    assert hrefs["/open"].label.startswith("unclosed")
    assert info.script_count == 2
    assert info.text.endswith("visible")


def test_scan_jsonld_limits() -> None:
    deep: object = "x"
    for _ in range(20):
        deep = {"child": deep}
    html = f'<script type="application/ld+json">{json.dumps({"a": deep, "name": "Top"})}</script>'
    assert scan_html(html).jsonld_names == ["Top"]
    huge = '<script type="application/ld+json">{"name":"' + "a" * 210_000 + '"}</script>'
    assert scan_html(huge).jsonld_names == []
    unclosed_title = scan_html("<title>Half")
    assert unclosed_title.title == "Half"


def test_scan_cost_is_bounded() -> None:
    nested = "<div>" * 200_000 + "<a href='/deep'>deep</a>" + "</div>" * 200_000
    started = time.perf_counter()
    info = scan_html(nested)
    assert time.perf_counter() - started < 10
    assert info.anchors == []  # beyond MAX_TAGS elements are ignored
    many = "<footer>" + "<a href='/x'>x</a>" * (MAX_TAGS + 10) + "</footer>"
    assert len(scan_html(many).anchors) < MAX_TAGS
    tail = "<p>" + "x" * MAX_SCAN_CHARS + "</p><a href='/late'>late</a>"
    assert scan_html(tail).anchors == []
