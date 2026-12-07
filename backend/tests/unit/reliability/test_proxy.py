"""Proxy parsing, validation, masking and client adapters (06 B4)."""

import pytest
from pydantic import SecretStr
from structlog.testing import capture_logs

from leadatlas.domain import ConfigError
from leadatlas.reliability import mask_url, parse_proxies, to_httpx_proxy, to_playwright_proxy
from leadatlas.reliability.proxy import MAX_PROXIES

USER = "alice"
PASSWORD = "s3cr3t-pw"  # noqa: S105 - test credential


@pytest.mark.parametrize(
    ("url", "label", "scheme"),
    [
        ("http://proxy.example:8080", "http://proxy.example:8080", "http"),
        ("https://proxy.example:443/", "https://proxy.example:443", "https"),
        ("socks5://10.0.0.1:1080", "socks5://10.0.0.1:1080", "socks5"),
        (
            f"http://{USER}:{PASSWORD}@proxy.example:3128",
            "http://proxy.example:3128 (auth)",
            "http",
        ),
        (f"https://{USER}@proxy.example:3128", "https://proxy.example:3128 (auth)", "https"),
        ("http://[2001:db8::1]:8080", "http://[2001:db8::1]:8080", "http"),
        ("HTTP://Proxy.Example:8080", "http://proxy.example:8080", "http"),
    ],
)
def test_proxy_parse_matrix_valid(url: str, label: str, scheme: str) -> None:
    (proxy,) = parse_proxies([url])
    assert proxy.label == label
    assert proxy.scheme == scheme


@pytest.mark.parametrize(
    ("url", "fragment"),
    [
        (f"socks5://{USER}:{PASSWORD}@proxy.example:1080", "SOCKS5 proxies with a username"),
        ("socks5h://proxy.example:1080", "scheme must be one of"),
        ("socks4://proxy.example:1080", "scheme must be one of"),
        ("ftp://proxy.example:21", "scheme must be one of"),
        ("http://proxy.example", "port is required"),
        ("http://proxy.example:0", "port is required"),
        ("http://proxy.example:99999", "not a valid proxy URL"),
        ("http://:8080", "host is missing"),
        ("http://proxy.example:8080/path", "no path, query or fragment"),
        ("http://proxy.example:8080?x=1", "no path, query or fragment"),
        ("proxy.example:8080", "scheme must be one of"),
    ],
)
def test_proxy_parse_matrix_invalid(url: str, fragment: str) -> None:
    with pytest.raises(ConfigError, match=fragment):
        parse_proxies([url])


def test_socks5_credentials_message_is_masked() -> None:
    with pytest.raises(ConfigError) as info:
        parse_proxies([f"socks5://{USER}:{PASSWORD}@host:1080"])
    assert "Entry: socks5://***@host:1080" in str(info.value)
    assert USER not in str(info.value)
    assert PASSWORD not in str(info.value)


def test_every_bad_entry_listed() -> None:
    with pytest.raises(ConfigError) as info:
        parse_proxies(["ftp://a:1", "http://ok.example:1", f"http://{USER}:{PASSWORD}@b"])
    text = str(info.value)
    assert "ftp://a:1" in text
    assert "http://***@b" in text
    assert PASSWORD not in text


def test_duplicates_kept_once_and_distinct_users_labelled_apart() -> None:
    proxies = parse_proxies(
        [
            "http://p.example:1",
            "http://p.example:1/",
            "http://u1:x@p.example:2",
            "http://u1:y@p.example:2",
            "http://u2:x@p.example:2",
        ]
    )
    assert [p.label for p in proxies] == [
        "http://p.example:1",
        "http://p.example:2 (auth)",
        "http://p.example:2 (auth) #2",
    ]


def test_too_many_proxies_rejected() -> None:
    urls = [f"http://p{i}.example:8080" for i in range(MAX_PROXIES + 1)]
    with pytest.raises(ConfigError, match="at most 100"):
        parse_proxies(urls)


def test_secretstr_input_accepted() -> None:
    (proxy,) = parse_proxies([SecretStr("http://p.example:1")])
    assert proxy.label == "http://p.example:1"


def test_proxy_never_leaks_password() -> None:
    (proxy,) = parse_proxies([f"http://{USER}:{PASSWORD}@proxy.example:3128"])
    with capture_logs() as logs:
        import structlog  # noqa: PLC0415 - local to show the logger sees only the model

        structlog.get_logger().warning("proxy.used", proxy=proxy.label, model=repr(proxy))
    for text in (repr(proxy), str(proxy), proxy.label, str(logs), proxy.model_dump_json()):
        assert PASSWORD not in text
        assert USER not in text


def test_percent_encoded_credentials_round_trip() -> None:
    (proxy,) = parse_proxies(["http://us%40er:p%3Ass@proxy.example:3128"])
    assert to_playwright_proxy(proxy) == {
        "server": "http://proxy.example:3128",
        "username": "us@er",
        "password": "p:ss",
    }
    assert to_httpx_proxy(proxy) == "http://us%40er:p%3Ass@proxy.example:3128"


def test_adapters_without_credentials() -> None:
    (proxy,) = parse_proxies(["socks5://[2001:db8::1]:1080"])
    assert to_playwright_proxy(proxy) == {"server": "socks5://[2001:db8::1]:1080"}
    assert to_httpx_proxy(proxy) == "socks5://[2001:db8::1]:1080"


def test_adapters_pass_through_direct() -> None:
    assert to_playwright_proxy(None) is None
    assert to_httpx_proxy(None) is None


@pytest.mark.parametrize(
    ("raw", "masked"),
    [
        ("http://u:p@h:1/path?token=x", "http://***@h:1"),
        ("u:p@h:1", "***@h:1"),
        ("http://h:1", "http://h:1"),
        ("http://alice:pa/ss@host:8080", "http://***@host:8080"),
        ("http://alice:1234/x@host:8080", "http://***@host:8080"),
        ("http://alice:pa?ss@host:8080", "http://***@host:8080"),
        ("http://alice:pa#ss@host:8080", "http://***@host:8080"),
        ("http://alice:p@ss@host:8080", "http://***@host:8080"),
    ],
)
def test_mask_url(raw: str, masked: str) -> None:
    assert mask_url(raw) == masked


@pytest.mark.parametrize(
    "password", ["Qx/Zk", "1234/Zk", "Qx?Zk", "Qx#Zk", "Qx@Zk", "Qx/Zk?Wv#Yu@Jn"]
)
@pytest.mark.parametrize("scheme", ["http", "socks5", "ftp"])
def test_unencoded_special_characters_never_leak(password: str, scheme: str) -> None:
    url = f"{scheme}://Alicia:{password}@host:8080"
    try:
        shown = " ".join(p.label + repr(p) for p in parse_proxies([url]))
    except ConfigError as exc:
        shown = str(exc)
    assert "Alicia" not in shown
    for fragment in ("Qx", "Zk", "1234", "Wv", "Yu", "Jn"):
        if fragment in password:
            assert fragment not in shown
    assert "host:8080" in shown
