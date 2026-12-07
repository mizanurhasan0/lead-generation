# 04. Enrich: website contacts, verification, tech detection

Module: `backend/src/leadatlas/enrich/`. It implements the enrichment ports of [01-contracts.md](01-contracts.md) section 4.4 (`SafeFetcher`, `PageRenderer`, `SiteCrawler`, `DomainVerifier`, `PhoneNormalizer`) and the pure extractor functions. Models, enums and settings named here without definition come from 01 and are not redefined.

Rules from [00-overview.md](00-overview.md) that shape this module:

- **Clean room.** Everything below is our own design. Research notes supplied ideas and facts only. No fingerprint database, list or code from a reference project is used.
- **No challenge solving.** On a detected bot wall we stop and return `FetchStatus.BLOCKED`. We never click, type into, wait out, or otherwise interact with a CAPTCHA, Turnstile or interstitial. A blocked HTTP fetch is **not** retried in the browser.
- **Business data only.** We read the business's own website. Social platforms are never fetched. Personal-profile URLs (for example LinkedIn `/in/`) are rejected.
- **Role addresses are kept.** `info@`, `mail@`, `kontakt@` are valid business contacts; they get `ContactFlag.ROLE`.
- **A failed check is not a negative.** DNS timeouts give `CheckOutcome(succeeded=False)`, never `exists=False`.
- **Remote failures are data.** No port method raises for a remote condition. Time comes from `Clock`; nothing calls `asyncio.sleep` or `datetime.now` directly (`asyncio.timeout` is allowed for enforcement).

## 0. Dependencies and shared definitions

| Library | Licence | Use |
|---|---|---|
| `httpx` (+ `socksio` extra) | BSD-3 / MIT | HTTP client |
| `idna` | BSD-3 | Host and mail-domain A-label conversion |
| `tldextract` | BSD-3 (bundled PSL snapshot is MPL-2.0 data) | Registrable domain |
| `selectolax` | MIT | HTML parsing, wrapped in `dom.py` only so it can be swapped |
| `charset-normalizer` | MIT | Last-resort charset guess |
| `phonenumbers` | Apache-2.0 | Phone parsing, matcher, line type |
| `dnspython` | ISC | MX and address lookups |
| `playwright` | Apache-2.0 | Renderer |

No GPL/AGPL dependency. No Wappalyzer data. Static lists (role local parts, free-mail, disposable, blocked domains, vendor handles, link keywords) are hand-written starter lists kept as text files in `crawl/data/` and `extract/data/`, one entry per line, `#` comments allowed.

**Registrable domain** (`urls.registrable_domain(url_or_host) -> str | None`): one module-level `tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None, fallback_to_snapshot=True, include_psl_private_domains=True)`. This uses only the snapshot shipped inside the package and never touches the network or disk cache. Result is `domain + "." + suffix`, lower case; `None` when either part is empty (IP literals, bare suffixes). Private suffixes are on, so `shop.myshopify.com` and `name.wixsite.com` are their own registrable domains. **Site label** = the leftmost label of a registrable domain (`rahimmotors` for `rahimmotors.com.bd`).

**Visible text** of a page (`dom.py`): text of `<body>` excluding `script`, `style`, `noscript`, `template`, `svg`, `textarea`, `select`, HTML comments, and any element with the `hidden` attribute or an inline style containing `display:none` or `visibility:hidden`; whitespace runs collapsed to one space. Two flattenings are produced:

- **spaced**: a space is inserted at every element boundary (normal reading text);
- **joined**: inline elements (`a abbr b bdi bdo code em font i label mark small span strong sub sup u wbr`) are concatenated with no separator, block elements and `<br>` give `\n`. This reassembles values split across tags.

Each flattening is produced twice: for the footer region and for the rest. **Footer region** = any element that is `<footer>`, has `role="contentinfo"`, or whose `id`/`class` contains the token `footer` or `colophon` (tokens split on whitespace, `-`, `_`). **Nav region** = `<nav>`, `<header>`, `role` of `navigation` or `banner`, or an `id`/`class` token in `nav navbar menu header topbar`.

**Error strings**: `FetchResult.error` and `WebsiteProfile.error` are `"<prefix>: <detail>"`, lower case, at most 200 chars, never containing credentials or page content. Prefixes: `url unsafe dns connect ssl timeout http redirect too_large non_html blocked breaker proxy render budget csr mismatch robots`.

**Logging**: counts and status at INFO; extracted values only at DEBUG.

## 1. SafeFetcher

```python
class HttpSafeFetcher:                                   # implements domain.ports.SafeFetcher
    def __init__(self, settings, limiter: RateLimiter, breaker: CircuitBreaker, clock: Clock,
                 proxies: ProxyPool | None = None, *,
                 resolver: HostResolver | None = None,              # default SystemResolver
                 transport: httpx.AsyncBaseTransport | None = None) # tests pass httpx.MockTransport
    async def fetch(self, url: str, *, timeout_s: float, max_bytes: int) -> FetchResult
    async def aclose(self) -> None

class HostResolver(Protocol):                            # enrich-internal, shared with the renderer
    async def resolve(self, host: str) -> tuple[str, ...]   # IP strings; () = no such host; TimeoutError on timeout
```

One GET per call, no retries (the crawler decides what to try next). `SystemResolver` uses `loop.getaddrinfo(host, None, type=SOCK_STREAM)` under `asyncio.timeout(dns_timeout_s)`.

### 1.1 URL normalisation (`urls.normalise_url`)

1. Strip ASCII whitespace. Empty, longer than 2,048 chars, or containing a control character, space or backslash: `ERROR`, `url: invalid`.
2. No `://`: prepend `https://`. Scheme is lower-cased and must be `http` or `https`, else `UNSAFE_TARGET`, `unsafe: scheme`.
3. Userinfo (`user@` or `user:pass@`) present: `UNSAFE_TARGET`, `unsafe: userinfo`.
4. Host: lower-case, strip one trailing dot, convert to A-labels with `idna` (UTS 46). Failure: `ERROR`, `url: bad host`.
5. Host shape must be either an IP literal accepted by `ipaddress.ip_address()` (strict dotted quad or bracketed IPv6), or a DNS name with at least 2 labels, each matching `[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?`, total at most 253 chars, last label not all digits. Everything else (single label, `2130706433`, `0x7f.1`, `127.1`): `UNSAFE_TARGET`, `unsafe: host`.
6. Names blocked without a DNS query: `localhost` and any name ending in `.localhost .local .internal .intranet .lan .home .corp .home.arpa .onion .test .invalid .example`: `UNSAFE_TARGET`, `unsafe: host`.
7. Port: scheme default, or an explicit port listed in `fetch_allowed_ports` (default 80, 443, 8080, 8443). Otherwise `UNSAFE_TARGET`, `unsafe: port`.
8. Empty path becomes `/`. Fragment dropped. Query kept unchanged.

### 1.2 Public-address rule (`netguard.is_public_ip`)

A host is allowed only if **every** address returned by the resolver is public. One non-public address rejects the host (`UNSAFE_TARGET`, `unsafe: non-public address`). The table is explicit; do not rely on `ipaddress.is_global`, whose meaning changed between Python versions.

| IPv4 range blocked | Meaning |
|---|---|
| `0.0.0.0/8` | "this network" |
| `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16` | private |
| `100.64.0.0/10` | carrier-grade NAT (also covers `100.100.100.200` metadata) |
| `127.0.0.0/8` | loopback |
| `169.254.0.0/16` | link-local, includes `169.254.169.254` cloud metadata |
| `192.0.0.0/24` | IETF protocol assignments |
| `192.0.2.0/24`, `198.51.100.0/24`, `203.0.113.0/24` | documentation |
| `192.88.99.0/24` | 6to4 relay anycast |
| `198.18.0.0/15` | benchmarking |
| `224.0.0.0/4` | multicast |
| `240.0.0.0/4` | reserved, includes `255.255.255.255` |
| `168.63.129.16/32` | Azure platform/metadata address |

IPv6: an address is allowed only if it is inside `2000::/3` **and** outside every range below. This one rule already rejects `::` (unspecified), `::1` (loopback), `::ffff:0:0/96` (IPv4-mapped), `::/96` (IPv4-compatible), `64:ff9b::/96` and `64:ff9b:1::/48` (NAT64), `100::/64` (discard), `fc00::/7` (unique local), `fe80::/10` (link-local), `fec0::/10` (site-local), `ff00::/8` (multicast). Tests name each of them.

| IPv6 range blocked inside `2000::/3` | Meaning |
|---|---|
| `2001::/23` | IETF protocol assignments: Teredo `2001::/32`, benchmarking `2001:2::/48`, ORCHID `2001:10::/28` and `2001:20::/28` |
| `2001:db8::/32`, `3fff::/20` | documentation |
| `2002::/16` | 6to4 (embeds an IPv4 address; rejected outright) |

A zone id (`%eth0`) rejects the address. An IP-literal host goes through the same table.

### 1.3 IP pinning with httpx (design)

Goal: the socket connects to exactly the address we validated, so a second DNS answer (rebinding) can never be used, while TLS and virtual hosting still see the real hostname.

**Chosen approach: literal-IP URL plus `Host` and SNI override.** After validation we rewrite only the authority of the request URL to the chosen IP (`https://93.184.216.34:443/path`, IPv6 in brackets), set the `Host` header to the original A-label host (plus `:port` when non-default), and pass the httpx request extension `extensions={"sni_hostname": <host>}`. httpx/httpcore then performs no DNS lookup, sends SNI for the real host, and verifies the certificate against that host. Client configuration:

- `httpx.AsyncClient(follow_redirects=False, trust_env=False, http2=False, verify=True, limits=httpx.Limits(max_keepalive_connections=0), transport=...)`.
- `max_keepalive_connections=0` is required: the pool is keyed by origin, which is now an IP, so a kept-alive TLS connection opened for `a.example` could otherwise be reused for `b.example` on the same shared-hosting IP.
- `trust_env=False` so `HTTP_PROXY`, `NO_PROXY` and `.netrc` cannot redirect or authenticate requests behind our back.
- Before sending, assert that the URL host parses as an IP and is in the validated set for this hop (defence against a refactor that drops the rewrite).
- Addresses are tried in order: all IPv4 first, then IPv6, resolver order within each family, at most 3 attempts; only connect-phase failures move to the next address.

Because the same rewritten URL is what a proxy receives (`CONNECT ip:443` or absolute-form `GET http://ip/`), the proxy never resolves a name for us either. Test `test_proxy_gets_ip_literal` asserts this, and `test_proxy_tunnel_tls_uses_hostname` asserts SNI and certificate hostname through a tunnel. If the pinned httpx/httpcore version cannot satisfy the second test, proxied HTTPS must fail closed with `ssl:`; it must never fall back to unverified TLS or to letting the proxy resolve the name.

**Alternative considered and rejected:** a custom `httpcore` network backend that resolves and validates inside `connect_tcp`. It keeps URLs untouched, but it cannot cover proxied requests (the backend only sees the proxy's address) and needs wiring through non-public httpx attributes.

### 1.4 Fetch algorithm

```
fetch(url, timeout_s, max_bytes):
  u = normalise_url(url)                       # 1.1; failure returns immediately, no breaker record
  seen = {u}; jar = {}; spent = 0
  for hop in 0 .. fetch_max_redirects:
      key = "site:" + (registrable_domain(u.host) or u.host)
      d = await breaker.allow(key)             # not allowed -> ERROR "breaker: open, retry in <n>s"
      await limiter.acquire(key)               # waiting here is NOT charged to timeout_s
      under asyncio.timeout(timeout_s - spent):
          ips = await resolver.resolve(u.host) # once per hop; () -> DNS_ERROR; any non-public -> UNSAFE_TARGET
          resp = await send_pinned(u, ips, jar)    # 1.3, streaming
          if resp is a redirect: u = next_url(resp) per 1.5; record_success(key); continue
          return classify(resp)                # 1.6-1.8, records breaker outcome
  return ERROR "redirect: too many"
```

`timeout_s` is a total budget for DNS, connect, TLS, every hop and the body; `spent` accumulates measured network time (via `Clock.now()`). httpx phase timeouts are set to `connect=min(5, remaining)`, `read=remaining`, `pool=remaining`. `elapsed_ms` is `spent`. `final_url` is the URL of the last hop that produced a response (hostname form, never the IP form).

Request headers: `User-Agent: <site_user_agent>` (honest, identifies the product, no browser impersonation), `Accept: text/html,application/xhtml+xml;q=0.9,*/*;q=0.5`, `Accept-Language: en,*;q=0.5`, httpx default `Accept-Encoding`. No `Referer`.

Cookie jar: per call only. `Set-Cookie` name/value pairs received on a hop are replayed on later hops **to the same host** within this one call (max 20 cookies, attributes ignored). This satisfies cookie-check redirects. Nothing is stored after the call returns.

### 1.5 Redirect rules

- Followed statuses: 301, 302, 303, 307, 308. `Location` is resolved against the current URL, then passed through all of 1.1 again; the next loop iteration re-resolves and re-validates (1.2). Every hop is pinned separately.
- Missing or empty `Location`: `ERROR`, `redirect: no location`.
- `https` to `http`: refused, `ERROR`, `redirect: https downgrade`. (The crawler may still try an explicit `http://` seed later.)
- Target fails 1.1 or 1.2: `UNSAFE_TARGET`, `unsafe: redirect to <reason>`.
- Target already in `seen` and no new cookie was set on this hop: `ERROR`, `redirect: loop`.
- More than `fetch_max_redirects` (5) hops: `ERROR`, `redirect: too many`.
- The fetcher does not judge site scope. The crawler compares `final_url` with the site domain.

### 1.6 Body handling

1. **Status first.** For status 403, 429 and every 5xx, read at most 51,200 bytes for marker detection (section 2) and return without `html`. Other 4xx: do not read the body.
2. **Content-type gate** (2xx only). Accept `text/html` and `application/xhtml+xml` (parameters ignored, case-insensitive). If the header is missing, read the first 512 bytes and accept only if, after an optional BOM and whitespace, they contain `<!doctype html`, `<html`, `<head` or `<body` (case-insensitive). Otherwise close the stream: `NON_HTML`, `non_html: <media type or "unknown">`, `html=None`.
3. **Byte cap.** Iterate `aiter_bytes()` (decompressed bytes, so a compression bomb is counted at its expanded size). When the running total would exceed `max_bytes`, keep exactly `max_bytes` bytes and close the stream. Result: `TOO_LARGE`, `too_large: cut at <max_bytes> bytes`, with `html` set to the decoded prefix cut back to the last `>` (so a half text node or half tag is never parsed). `Content-Length` is not trusted and not used as a shortcut.
4. **Decode** (`decode.decode_html(body, content_type) -> str`), first rule that applies:
   1. BOM: UTF-8, UTF-16 LE, UTF-16 BE.
   2. The body decodes as strict UTF-8 (valid multi-byte UTF-8 is practically never accidental; this beats servers that send a default `charset=ISO-8859-1` header for UTF-8 pages).
   3. `charset` parameter of `Content-Type`, when Python knows the codec. `iso-8859-1`, `latin1` and `ascii` are read as `windows-1252`.
   4. `<meta charset=...>` or `<meta http-equiv="Content-Type" content="...charset=...">` within the first 4,096 bytes.
   5. `charset_normalizer.from_bytes(body[:200_000]).best()`.
   6. `windows-1252`.
   Every decode uses `errors="replace"` and never raises. NUL characters are removed.
5. A 2xx response with an empty body returns `HTTP` with `html=""`; the crawler treats it as a render candidate (section 2.2).

### 1.7 Result and breaker mapping

| Condition | `FetchStatus` | `error` | Breaker record on the hop's key |
|---|---|---|---|
| URL rule failed (1.1) | `ERROR` or `UNSAFE_TARGET` | `url: ...` / `unsafe: ...` | none (no request made) |
| Breaker open | `ERROR` | `breaker: open, retry in <n>s` | none |
| Resolver returned no address | `DNS_ERROR` | `dns: no such host` | failure `CONNECTION` |
| Resolver timed out or failed | `DNS_ERROR` | `dns: timeout` / `dns: failed` | failure `CONNECTION` |
| Any resolved address non-public | `UNSAFE_TARGET` | `unsafe: non-public address` | none |
| Connect refused, reset, unreachable (all tried addresses) | `ERROR` | `connect: refused` / `connect: reset` / `connect: unreachable` | failure `CONNECTION` |
| An `ssl.SSLError` anywhere in the exception's `__cause__`/`__context__` chain | `SSL_ERROR` | `ssl: certificate verify failed` / `ssl: hostname mismatch` / `ssl: handshake failed` | failure `OTHER` |
| Total budget exceeded, or httpx connect/read/pool timeout | `TIMEOUT` | `timeout: connect` / `timeout: read` / `timeout: total` | failure `TIMEOUT` |
| Redirect problem (1.5) | `ERROR` | `redirect: ...` | success (the server answered) |
| Status 429 | `BLOCKED` | `blocked: http 429` | failure `HTTP_429` |
| Status 403, no vendor marker | `BLOCKED` | `blocked: http 403` | failure `HTTP_403` |
| Bot wall detected (section 2.1), any status | `BLOCKED` | `blocked: <vendor> challenge` | failure `BOT_WALL` (`CAPTCHA` for the generic group) |
| Other 5xx | `ERROR` | `http: <status>` | failure `HTTP_5XX` |
| Other 4xx (401, 404, 410, ...) | `ERROR` | `http: <status>` | success |
| Not HTML | `NON_HTML` | `non_html: ...` | success |
| Over the byte cap | `TOO_LARGE` | `too_large: ...` | success |
| 2xx HTML | `HTTP` | `None` | success |
| Proxy refused, unreachable, or 407 | `ERROR` | `proxy: connect failed` / `proxy: auth required` | none; `ProxyPool.report(proxy, ok=False)` |
| Malformed response (`httpx.RemoteProtocolError`, `DecodingError`) | `ERROR` | `http: protocol error` | failure `OTHER` |

`http_status` and `content_type` are filled whenever a response line was received. Caught exception types are `httpx.HTTPError`, `OSError`, `ssl.SSLError`, `TimeoutError`, `UnicodeError`; anything else is a programmer error and propagates.

### 1.8 Rate limiting, breaker, proxy

- Limiter and breaker keys are always `site:<registrable domain>` of the **current hop's** host (the bare IP for IP-literal hosts). Every hop and every renderer navigation acquires the limiter. Shared helper: `throttle.SiteGate(limiter, breaker)`.
- Exactly one breaker record per hop (success or failure, per the table). Never record twice for one hop.
- Proxy: only when `site_fetch_use_proxy` is true and a pool exists. `proxy = proxies.acquire(key)` per call; `None` means direct. The proxy URL goes to httpx (`proxy=` on a per-proxy client held in a small dict keyed by `proxy.label`). `report(proxy, ok=True)` after any response from the target; `ok=False` only for proxy-level failures. Logs use `proxy.label`, never `proxy.url`.

## 2. Bot-wall and client-rendered detection (`botwall.py`)

Pure functions, used by both the fetcher and the renderer:

```python
def detect_bot_wall(http_status: int | None, headers: Mapping[str, str], html: str) -> BotWall | None
        # BotWall(vendor: str, cause: FailureCause, detail: str)
def detect_csr(html: str, page: ParsedPage) -> str | None        # reason "shell" | "noscript" | "empty" | None
```

### 2.1 Bot wall

Markers are matched case-sensitively as plain substrings on the first 50,000 chars of HTML, except those marked (i). **S** = strong, **W** = weak. The table is a module constant and is expected to need tuning; every change needs a fixture.

| Vendor | Strong markers | Weak markers |
|---|---|---|
| `cloudflare` | `<title>Just a moment...</title>`; `_cf_chl_opt`; `/cdn-cgi/challenge-platform/`; `cf-browser-verification`; `id="challenge-form"`; `challenge-error-text`; `<title>Attention Required! \| Cloudflare</title>`; `cf-error-details` | `challenges.cloudflare.com`; `cf-turnstile`; `Checking your browser before accessing`; `Enable JavaScript and cookies to continue`; `Sorry, you have been blocked`; `Ray ID:`; header `server: cloudflare` |
| `perimeterx` | `Press & Hold to confirm you are`; `px-captcha`; `_pxAppId`; `captcha.px-cdn.net` | `Access to this page has been denied`; `perimeterx` (i) |
| `incapsula` | `_Incapsula_Resource`; `Incapsula incident ID` | `Request unsuccessful.`; `visid_incap_`; header `x-iinfo`; header `x-cdn` containing `Incapsula` or `Imperva` |
| `akamai` | `sec-if-cpt-container`; `/_sec/cp_challenge/`; `errors.edgesuite.net` | `<title>Access Denied</title>`; `You don't have permission to access`; `Reference #`; header `server: AkamaiGHost` |
| `datadome` | `captcha-delivery.com`; `var dd={` | header `x-datadome`; header `x-dd-b`; `datadome` (i) |
| `generic` | none | `g-recaptcha`; `h-captcha`; `hcaptcha.com/1/api.js`; `verify you are human` (i); `are you a robot` (i); `unusual traffic` (i); `Pardon Our Interruption`; `captcha` inside `<title>` (i) |

Decision, first match wins:

1. Header `cf-mitigated: challenge`: wall, vendor `cloudflare`.
2. Status 429: blocked by status (`HTTP_429`). Status 403: blocked by status (`HTTP_403`); if at least 1 marker of a non-generic vendor is present the result is a wall for that vendor instead (`BOT_WALL`).
3. Status 503 with at least 1 strong marker, or at least 2 distinct markers: wall. A 503 without that is an ordinary `http: 503`.
4. Any other status, including 2xx: wall only if the page is **small** (`len(html) < 50_000` **and** visible text shorter than 1,000 chars) **and** it has at least 2 distinct markers of which at least 1 is strong, or at least 3 distinct weak markers.

The small-page guard is what keeps a normal page with a Turnstile-protected contact form, or an article that mentions Cloudflare, from being treated as a wall. Vendor = the group with the most matched markers (ties: table order). Cause is `BOT_WALL`, or `CAPTCHA` when the winning group is `generic`.

### 2.2 Client-side rendered ("try the renderer")

Evaluated only on a 2xx HTML page that is not a wall. `links` = number of `<a href>` elements; `text` = length of visible text.

| Reason | Rule |
|---|---|
| `shell` | `len(html) < 5_000` and an app mount is present (`id="root"`, `id="__next"`, `id="app"`, `id="__nuxt"`, `data-reactroot`, `ng-app`, `<app-root`) and `links < 5` |
| `noscript` | a `<noscript>` block contains (i) `enable javascript`, `javascript aktivieren`, `activer javascript`, `habilitar javascript`, `attiva javascript` or `ativar javascript`, and `text < 200` |
| `empty` | `text < 200` and (`len(html) > 20_000`, or the page has at least one `<script` and `links < 3`, or `len(html) < 500`) |

### 2.3 Sticky per site (state kept by the crawler for one crawl)

- `site_blocked`: set by a wall on any page, by status 429 on any page, by 403 on the homepage, or by the second 403 in the crawl. Once set, no further fetch or render is made for the site. Contacts already found are kept.
- `site_csr`: set when a page was classified CSR **and** rendering helped (rendered visible text at least 200 chars and more than twice the HTTP text). Later pages skip the HTTP fetch and go straight to the renderer until `render_max_per_site` is used up; after that the crawl stops with `budget: render cap reached`.
- `render_useless`: set when rendering did not help. No more renders for this site; HTTP HTML is used as it is.

## 3. PageRenderer (`render.py`)

```python
class PlaywrightPageRenderer:                            # implements domain.ports.PageRenderer
    def __init__(self, settings, limiter, breaker, clock, proxies: ProxyPool | None = None, *,
                 resolver: HostResolver | None = None, launcher: BrowserLauncher | None = None,
                 forward: Forward = continue_route, egress: EgressFactory | None = None)
    async def render(self, url: str, *, timeout_s: float) -> FetchResult
    async def aclose(self) -> None
```

Used only for pages classified in 2.2. Never used for `BLOCKED` results.

- **Browser.** One lazily started browser (`channel="chrome"`, headless, launch flags `--webrtc-ip-handling-policy=disable_non_proxied_udp` and `--disable-quic`, see "Egress"), default user agent untouched. A fresh `BrowserContext` per call (`service_workers="block"`, `accept_downloads=False`, `ignore_https_errors=False`, viewport 1366x900), closed in `finally`. If the browser is gone, relaunch once; if Chrome cannot start, return `ERROR`, `render: browser unavailable` (logged once) so enrichment continues over HTTP.
- **Concurrency.** A global semaphore of `render_concurrency` (2). The per-site cap `render_max_per_site` (3) is enforced by the crawler. Rendering within one site is sequential.
- **No input, ever.** The renderer performs no click, key press, scroll, hover or form fill, and dismisses dialogs automatically. It does not handle cookie banners.
- **Pre-flight.** `normalise_url`, breaker `allow`, limiter `acquire`, then resolve and validate the host (1.2) exactly as the fetcher does.
- **Egress proxy** (`render/egress.py`; the safety boundary). Routing alone cannot contain Chrome: it does not see WebSockets or the redirects Chrome follows itself. Each render therefore starts its own loopback HTTP proxy and creates its context with `proxy={"server": <it>, "bypass": "<-loopback>", "username", "password"}` (`<-loopback>` removes Chrome's implicit bypass for localhost). The browser is launched with a bogus global proxy so a context without one fails closed.
  - *Credentials.* Every render gets random credentials (`secrets`); a request without the matching `Proxy-Authorization: Basic` (constant-time compare) gets `407` and is not forwarded, so no other local process can use the listener.
  - *Validation.* `CONNECT` targets must be bare authority form `host:port` or `[v6]:port` (no userinfo, no path, port 1 to 65535 without leading zeros); plain HTTP must be absolute-form `http://`. The URL then passes 1.1 and 1.2 through the render's shared host table (one lookup per host, shared with routing), and the proxy connects only to a validated IP: Chrome never resolves a name. Plain-HTTP WebSocket upgrades are refused (`wss` is closed by `context.route_web_socket`). A refusal answers `403` and is recorded; a failed main navigation reports the latest refusal's status and error (for example `UNSAFE_TARGET`, `unsafe: redirect to non-public address`).
  - *One request per plain-HTTP connection.* The proxy forwards exactly one request head (origin form, `Host` from the validated URL, hop-by-hop headers removed, `Connection: close`) and exactly its `Content-Length` body; chunked or ambiguous request framing is refused. Every response head is rewritten with `Connection: close` and `Proxy-Connection: close`, the exchange ends after the response body, and anything else the client sends on that connection is discarded, never forwarded. `CONNECT` tunnels are opaque TLS to the one validated address.
  - *Non-TCP traffic.* The proxy sees only TCP. `--webrtc-ip-handling-policy=disable_non_proxied_udp` stops STUN and TURN over UDP (TURN over TCP goes through the proxy and is refused like any other private target); `--disable-quic` turns off HTTP/3 and QUIC.
  - *Layers.* Request routing (below) and the post-hoc address check are extra layers behind the egress proxy, not the boundary.
- **Request routing.** `context.route("**/*", handler)`:
  - abort resource types `image`, `media`, `font`, `stylesheet`, `websocket`, `manifest`, `texttrack`, `eventsource`, `ping`, `other`;
  - for `document`, `script`, `xhr`, `fetch`: abort unless the scheme is http(s) and the host passes 1.1 and 1.2 (results cached per host for this call); otherwise continue.
- **Post-hoc address check.** For the main document response and every continued `xhr`/`fetch`/`script` response, read `response.server_addr()`. The render's own egress proxy address is expected and skipped; any other non-public address means a connection bypassed the proxy: discard everything and return `UNSAFE_TARGET`, `unsafe: browser reached non-public address`.
- **Wait strategy and budgets** (all inside `asyncio.timeout(timeout_s)`):
  1. `page.goto(url, wait_until="domcontentloaded", timeout=(timeout_s - 3) s)`.
  2. Run `detect_bot_wall` on the main response status, headers and `page.content()`. A wall returns `BLOCKED` at once.
  3. `wait_for_load_state("networkidle")` capped at `render_networkidle_s` (2 s); a timeout here is ignored.
  4. `wait_for_function` until `document.body.innerText.length >= 200`, capped at `min(render_settle_s (8 s), remaining - 1 s)`; a timeout here is ignored.
  5. `html = page.content()`; run `detect_bot_wall` again (a challenge can appear after a script redirect).
- **Result.** `RENDERED` with the serialized DOM as `html`, `final_url=page.url`, `http_status` and `content_type` from the main response. Other outcomes: `BLOCKED` (wall), `TIMEOUT` (`timeout: navigation`, step 1 did not finish), `NON_HTML` (main response is not HTML or a download started), `UNSAFE_TARGET`, `ERROR` (`render: <short reason>`). A DOM longer than `fetch_max_bytes` chars is cut at the last `>` and returned as `TOO_LARGE`.
- **Breaker.** One record per navigation, using the mapping of 1.7.
- **Proxy.** When `site_fetch_use_proxy` is true Chrome still talks only to the egress proxy, which chains each validated connection to the pool's HTTP proxy as `CONNECT <validated IP>:<port>` (the upstream never resolves names; userinfo is percent-decoded into `Proxy-Authorization: Basic`). The upstream socket is closed on every failure, including a timeout and a reply head over 64 KiB. Upstream failures return `ERROR`, `proxy: connect failed`, or `proxy: auth required` when the upstream answers `407`; the proxy is reported bad and the breaker gets no record. A SOCKS site proxy is not supported by the renderer: return `ERROR`, `proxy: socks unsupported by renderer` before any navigation; never fall back to a direct connection.

## 4. Crawl policy and SiteCrawler (`crawl.py`, `links.py`, `urls.py`)

```python
class DefaultSiteCrawler:                                # implements domain.ports.SiteCrawler
    def __init__(self, settings, fetcher: SafeFetcher, renderer: PageRenderer | None,
                 phones: PhoneNormalizer, clock: Clock)
    async def crawl(self, website_url: str, hints: ListingHints, mode: EnrichMode) -> WebsiteProfile
```

`crawl` never raises for remote conditions. Programmer errors propagate; per-site isolation is the orchestrator's job (06). `EnrichMode.OFF` is never passed; if it is, raise `InvalidInput`.

### 4.1 Limits per mode

| Mode | Max pages (homepage included) | Link depth | Min link score | Fetch attempts cap | Wall clock |
|---|---|---|---|---|---|
| `HOMEPAGE` | 1 | 0 | n/a | 4 (seed variants) | `crawl_budget_s` first value (60 s) |
| `KEY_PAGES` | `crawl_pages_key` (6) | 1 | 60 | 12 | 60 s |
| `DEEP` | `crawl_pages_deep` (20) | 2 | 10 | 40 | 120 s |

`pages_crawled` counts pages whose HTML reached the extractors. An attempt is any fetch or render call, successful or not.

### 4.2 Scope and identity

- `input_domain` = `registrable_domain(website_url)`. **`WebsiteProfile.domain` is always `input_domain`**, never the redirect target, so the cache key computed by the orchestrator equals the stored value. If it is `None`, use the lower-cased host, or the trimmed input (max 253 chars) when the URL does not parse.
- `site_domain` = registrable domain of the homepage's final URL. A link is **in scope** when its registrable domain equals `site_domain` (subdomains included). A page whose `final_url` leaves scope is dropped and counted as a failed attempt.
- If the homepage redirects to a different registrable domain, that domain becomes `site_domain` (rebrands). Exception: if it is a social platform host (section 6.3), no page is parsed; the profile gets one social contact when the platform parser accepts the URL (evidence: homepage, from href), `pages_crawled=0`, `error="redirect: social profile"`.
- The crawl is **per site, not per branch**: the seed is always the site root, because the profile is cached per domain and shared by every listing on it. The listing's deep path is not crawled, with one exception in 4.3.

### 4.3 Seed probing

Let `H` be the listed host and `flip(H)` the host with `www.` added or removed (no flip when `H` has any other subdomain). Variants are tried one after another, each a `SafeFetcher.fetch` with `timeout_s=min(fetch_timeout_s, remaining budget)`:

1. `https://H/`  2. `https://flip(H)/`  3. `http://H/`  4. `http://flip(H)/`

The first result with `html` (status `HTTP`, or `TOO_LARGE`) is the homepage. `start_url` is always variant 1. Rules between variants:

| Failure of a variant | Effect |
|---|---|
| `UNSAFE_TARGET`, `BLOCKED`, breaker open | stop probing |
| `DNS_ERROR` | skip remaining variants with the same host |
| `TIMEOUT` | continue; stop after the second timeout |
| `SSL_ERROR`, `ERROR`, `NON_HTML` | continue |

If every variant failed with `http: 404` or `http: 410` and the listed URL has a non-root path, try the listed URL itself once (tracking parameters removed) as the homepage. This covers path-hosted sites.

**Soft redirects** (at most 2 per crawl, homepage only): when visible text is under 200 chars and the page has `<meta http-equiv="refresh">` with delay at most 5 s, or a `<frameset>`/single full-page `<iframe>` with a `src`, fetch that target as the homepage. Normal scope and safety rules apply.

### 4.4 URL dedup key (`urls.dedup_key`)

Lower-case host without leading `www.`; scheme ignored; default port dropped; path percent-normalised, trailing slash removed, a final `index.html`, `index.htm`, `index.php` or `default.aspx` removed; fragment dropped; query parameters `utm_*`, `gclid`, `gbraid`, `wbraid`, `gad_source`, `fbclid`, `msclkid`, `yclid`, `igshid`, `srsltid`, `mc_cid`, `mc_eid`, `_ga`, `_gl`, `ref` removed; the rest sorted by name then value. Key = `host + path + "?" + query`. A URL is fetched at most once per crawl by this key, and a fetched page's `final_url` key is also marked seen.

### 4.5 Link extraction and scoring (`links.py`)

Source: `<a href>` and `<area href>` only, resolved against the page's final URL (or `<base href>` when that is in scope). Kept when http(s), in scope, not seen, and not skipped (4.6).

`score = bucket + 20 (anchor in footer region) + 10 (anchor in nav region) - 10 * (target depth - 1)`. Homepage links have depth 1 and no penalty.

**Bucket matching is by whole token, never substring.** Normalise a path segment: percent-decode, lower-case, drop a `.html .htm .php .aspx .jsp` extension, split into tokens on `-`, `_`, `.`. A segment matches a keyword when the segment has at most 4 tokens and the keyword's tokens occur in it as a contiguous run. Only the last 3 segments are examined. The anchor label (whitespace collapsed, lower-cased, at most 30 chars, at most 4 words) is matched the same way; hyphens in keywords stand for spaces there. A link's bucket is the highest bucket matched by any segment or by its label; `contactless-payment` does not match `contact`.

| Bucket | `page_kind` | Keywords (starter list, in `data/link_keywords.txt`) |
|---|---|---|
| 100 | `contact` | en `contact contacts contact-us contactus get-in-touch reach-us enquiry enquiries inquiry`; de `kontakt kontaktformular kontaktieren`; fr `contactez-nous nous-contacter coordonnees`; es `contacto contactenos contactanos contactar`; it `contatti contatto contattaci`; pt `contato contactos fale-conosco contacte-nos`; bn `jogajog jogajog-korun যোগাযোগ` |
| 90 | `legal` | `impressum imprint legal-notice legal-disclosure site-notice anbieterkennzeichnung mentions-legales aviso-legal note-legali` |
| 80 | `about` | en `about about-us aboutus who-we-are our-story team our-team company staff people management leadership`; de `ueber-uns uber-uns über-uns wir-ueber-uns unternehmen`; fr `a-propos qui-sommes-nous equipe notre-equipe societe`; es `sobre-nosotros quienes-somos nosotros equipo empresa acerca-de`; it `chi-siamo azienda`; pt `sobre sobre-nos quem-somos equipa`; bn `amader-somporke amader-shomporke amader-kotha আমাদের-সম্পর্কে` |
| 65 | `other` | en `locations location branches branch stores store-locator offices find-us directions showroom outlets`; de `standorte standort filialen anfahrt`; fr `magasins agences nos-agences plan-d-acces`; es `sucursales ubicacion ubicaciones tiendas donde-estamos`; it `sedi dove-siamo negozi punti-vendita`; pt `lojas unidades onde-estamos localizacao`; bn `shakha thikana শাখা ঠিকানা` |
| 60 | `other` | en `support help helpdesk customer-service customer-care faq`; de `hilfe kundenservice kundendienst`; fr `aide assistance service-client`; es `ayuda soporte atencion-al-cliente`; it `assistenza supporto aiuto`; pt `ajuda suporte atendimento`; bn `sahajjo সহায়তা` |
| 50 | `other` | `careers career jobs vacancies join-us work-with-us karriere stellenangebote carrieres recrutement emploi empleo trabaja-con-nosotros lavora-con-noi carreiras trabalhe-conosco vagas` |
| 40 | `legal` | `privacy privacy-policy terms terms-of-service terms-and-conditions cookie-policy datenschutz datenschutzerklaerung agb confidentialite politique-de-confidentialite cgv privacidad politica-de-privacidad terminos informativa-privacy privacidade politica-de-privacidade termos` |
| 10 | `other` | anything else |

Queue order: score descending, then first-seen order (page order, then document order). Per-bucket cap so one bucket cannot use the whole budget: `KEY_PAGES` at most 2 pages per bucket; `DEEP` at most 4 per bucket for buckets 40 and above, unlimited for bucket 10.

**Blind probes.** When the homepage yields no link with bucket 80 or higher and the mode is not `HOMEPAGE`, enqueue up to `crawl_blind_probes` (2) guessed paths, chosen by region (`hints.country_code`, else the ccTLD region of 6.2): DE/AT/CH `/kontakt`, `/impressum`; FR/BE `/contact`, `/mentions-legales`; ES/MX/AR/CO/CL `/contacto`, `/contact`; IT `/contatti`, `/contact`; PT/BR `/contato`, `/contact`; all others `/contact`, `/about`. A probe answering `http: 404/410` is not an attempt and not a failure. A probe is discarded when its final dedup key equals the homepage's, or its `<title>` contains (i) `404`, `not found`, `nicht gefunden`, `introuvable`, `no encontrada`, `non trovata` or `não encontrada`.

### 4.6 Skip rules

- Scheme other than http(s) (`mailto:`, `tel:`, `javascript:`, `data:`, `sms:`, `whatsapp:`), fragment-only links, links with a `download` attribute.
- Asset extensions: `png jpg jpeg gif svg webp avif bmp ico tif tiff css js mjs map json xml rss atom pdf doc docx xls xlsx ppt pptx zip rar 7z gz tar mp3 mp4 m4a m4v mov avi wmv webm ogg wav woff woff2 ttf eot otf apk exe dmg ics vcf`.
- A path segment equal to: `login signin sign-in logout register signup sign-up account my-account wp-admin wp-login.php admin cart basket checkout wishlist search tag tags category categories author feed rss cdn-cgi`.
- Pagination and archives: segment `page` followed by a number; a `/YYYY/MM/` pair; query names `s q search page p paged replytocom add-to-cart orderby filter sort`.
- Traps: more than 3 query parameters, more than 6 path segments, or URL longer than 200 chars.

### 4.7 Crawl algorithm

1. Compute identity (4.2). An unusable URL returns a profile with the fetcher's status (`ERROR` or `UNSAFE_TARGET`) and no fetch.
2. Probe seeds (4.3), follow soft redirects. No homepage: return a profile whose `fetch_status` follows 11.2.
3. If `detect_csr` fires on the homepage, render it (4.8).
4. Fix `site_domain`. Build `PageDoc(url=final_url, html, is_homepage=True, page_kind=PageKind.HOME)`. Before every request of the crawl (seeds, pages, probes, renders) the robots rule of 4.10 is applied.
5. Run the wrong-website guard (section 5). If it fires, return the mismatch profile.
6. Extract contacts, links and tech signals from the homepage. `HOMEPAGE` mode stops here.
7. Build the queue (4.5), add blind probes when needed.
8. Loop: pop up to `crawl_site_parallel` (2) URLs in queue order, fetch them concurrently, then process the results **in queue order** (never completion order, so runs are deterministic). For each page: scope check, CSR handling, extraction; in `DEEP`, add its links with depth 2. After each batch evaluate the stop conditions.
9. Aggregate, rank (section 7), assemble (section 11).

| Stop condition | Sets `error` |
|---|---|
| Queue empty, or page limit reached | no |
| Early exit (4.9) | no |
| Attempts cap reached | no |
| Remaining budget under 2 s (checked before each batch; each fetch gets `timeout_s=min(fetch_timeout_s, remaining)`) | `budget: wall clock` |
| `crawl_max_consecutive_failures` (3) failed attempts in a row | `budget: consecutive failures` |
| `site_blocked` (2.3) | the `blocked: ...` text of the triggering fetch |
| Render cap reached while `site_csr` | `budget: render cap reached` |

Single failed sub-pages (for example one 404) do not set `error`.

### 4.8 Render escalation

A page classified by 2.2 is rendered when all hold: a renderer is configured, `render_useless` is not set, fewer than `render_max_per_site` renders were used in this crawl, and the remaining budget is at least `render_min_budget_s` (5 s). Call `renderer.render(url, timeout_s=min(render_timeout_s, remaining))`.

- `RENDERED`: use the rendered HTML; update `site_csr` / `render_useless` (2.3).
- `BLOCKED`: set `site_blocked`.
- Any other failure, or render not allowed: keep the HTTP HTML for extraction (shells can still carry meta tags and JSON-LD). The page's status for 11.2 is the render failure, or `BUDGET_EXHAUSTED` (`budget: render not available`) when the render was not attempted. With no renderer configured the text is `csr: renderer disabled`.

### 4.9 Early exit

Early exit must not starve phones or socials in favour of the first email. It is allowed only when both hold:

1. **Mandatory set done**: the homepage, the best queued link of bucket 100 and the best queued link of bucket 90 (when they exist) have been attempted.
2. **All three kinds satisfied**, computed with the real ranking of section 7 over the evidence so far: at least one email, one phone and one social contact each have confidence at or above `official_confidence_threshold`.

A site with no published email therefore never exits early and uses its full (small) page budget; that is intended, since phones and socials on later pages matter most exactly there. `DEEP` has one more exit: stop when every queued link of bucket 60 or higher is done and 6 pages in a row added no new contact value.

### 4.10 robots.txt (owner decision) and sitemaps

**robots.txt is respected** when `crawl_respect_robots` is true (default; D:X12 in [_reviews/decisions-phase1.md](_reviews/decisions-phase1.md)). Semantics follow RFC 9309:

1. Per origin (scheme, host, port) the crawler fetches `/robots.txt` once per crawl, lazily, before the first request to that origin, through an enrich-internal text fetch that shares `SafeFetcher`'s URL rules, public-address check, pinning, limiter and breaker (`HttpSafeFetcher.fetch_text`, media types `text/plain` or none, at most 512 KiB, redirects as in 1.5). It is not a page, not an attempt, and not counted in `pages_crawled`. At most 4 robots fetches per crawl (one per seed origin).
2. Outcome: 2xx → parse; 4xx (including 404) → no restrictions; 5xx, timeout, DNS or connection failure → the whole origin is disallowed for this crawl (RFC 9309 §2.3.1.4).
3. Group selection: the group whose `User-agent` line matches our product token `leadatlas` (case-insensitive, taken from `site_user_agent`), else the `*` group, else no rules. Rules: `Allow` and `Disallow` with `*` and `$` wildcards; the longest matching path wins, `Allow` wins a tie; an empty `Disallow` allows everything. Lines longer than 2,000 characters and parse errors are ignored. `Crawl-delay` is ignored (per-domain pacing is `site_min_interval_s`).
4. A disallowed URL is never fetched or rendered. A disallowed seed variant is skipped like a failed variant; links and blind probes are dropped before they enter the queue. If no homepage can be fetched because of robots, the profile has `fetch_status = ERROR`, `pages_crawled = 0`, `error = "robots: disallowed"`.
5. With `crawl_respect_robots = false` none of this happens (no robots request).

**No sitemap discovery in v1.** Reasons: (1) contact, legal and about pages are linked from the navigation or footer of nearly every small-business site, and link scoring finds them; (2) discovery costs 1 to 3 extra requests per site under a 1 request/second limiter; (3) it needs an XML path and hardened XML parsing of untrusted input; (4) blind probes (4.5) cover script-built menus at a cost of at most 2 requests, only when needed.

## 5. Wrong-website guard (`mismatch.py`)

```python
def listing_matches(page: ParsedPage, site_domain: str, hints: ListingHints) -> GuardVerdict
        # GuardVerdict(fired: bool, phone: Signal, name: Signal, category: Signal); Signal = MATCH | FAIL | UNKNOWN
```

Run once, on the homepage (after rendering if it was rendered). **Guard text** = spaced visible text + `<title>` + meta description + `og:site_name` + JSON-LD `name`, `legalName`, `alternateName`, casefolded with diacritics stripped (NFKD, combining marks removed). **Digit stream** = guard text plus all `tel:` hrefs and JSON-LD `telephone` values, with every Unicode decimal digit mapped to ASCII and the characters space, NBSP, `( ) . - / +` removed.

| Signal | MATCH | FAIL | UNKNOWN |
|---|---|---|---|
| Phone | the national significant number of `hints.phone_e164` (at least 7 digits) is a substring of the digit stream | number given, not found | no phone in hints |
| Name | any name token is a whole word in the guard text; or a token of 4+ chars is a substring of the site label; or the acronym of all name words (3+ letters) equals the site label | tokens exist, are script-compatible, none found | no usable token, or script-incompatible |
| Category | any category token's first 5 chars are the prefix of a word in the guard text | tokens exist, script-compatible, none found | no category, no usable token, or script-incompatible |

Tokens: split `hints.name` / `hints.category` on non-alphanumeric characters after the same folding. Drop tokens shorter than 3 chars (4 for category) and stop words: legal forms `ltd limited llc inc corp co company gmbh ag kg ug ohg sarl sas sa srl spa sl bv nv pvt plc pty lda ltda`; function words `the and of for der die das und le la les de du des et el los las il lo di da do dos`. For scripts written without spaces (CJK, Thai) tokens are matched as substrings (2+ chars).

**Non-Latin scripts.** The script of a character is the first word of `unicodedata.name()` (`LATIN`, `BENGALI`, `ARABIC`, `CYRILLIC`, `CJK`, ...). A token is **script-compatible** with the page when its script accounts for at least 10% of the alphabetic characters of the guard text, or at least 200 characters. A Bengali-named listing on an English-language site (or the reverse) therefore yields `UNKNOWN`, not `FAIL`, for name and category. If the guard text has fewer than 200 characters, name and category are `UNKNOWN`.

**Firing rule:** `fired = name is FAIL and phone is not MATCH and category is not MATCH and (number of FAIL signals >= 2)`. The guard needs a comparable failed name plus one more comparable failure; missing evidence can never fire it.

When it fires: stop the crawl; `mismatch=True`, `contacts=()`, `tech=None`, `email_host=None`, `pages_crawled=1`, `title`/`description` kept (they show the user what the site is), `fetch_status` = the homepage's status, `error="mismatch: listing phone, name and category not found on homepage"`.

## 6. Extractors (`extract/`)

Public, pure, deterministic:

```python
def extract_emails(doc: PageDoc) -> tuple[EmailCandidate, ...]
def extract_phones(doc: PageDoc, *, regions: tuple[str, ...] = ()) -> tuple[PhoneCandidate, ...]
def extract_socials(doc: PageDoc) -> tuple[SocialCandidate, ...]
```

Each parses the page with `dom.parse_page(doc) -> ParsedPage`; the crawler parses once and calls the `*_from_parsed(page, ...)` twins. Candidates are frozen dataclasses with slots:

```python
class Evidence:        page_url: str; page_kind: str; is_homepage: bool
                       from_href: bool      # mailto:/tel:/anchor href, not text
                       in_footer: bool; in_structured: bool      # JSON-LD or microdata
                       in_credit: bool      # vendor-credit context, see below
                       labelled: bool       # phones only: a phone label precedes the number
class EmailCandidate:  email: str (lower case, validated); source: MAILTO|TEXT|JSONLD|ATTR|CFEMAIL|DEOBFUSCATED; evidence
class PhoneCandidate:  e164: str; region: str; source: TEL_HREF|WHATSAPP|JSONLD|TEXT; evidence
class SocialCandidate: platform: SocialPlatform; url: str (canonical); handle: str; source: ANCHOR|JSONLD|META|RAW_HTML; evidence
```

One candidate per distinct (value, source) per page, booleans OR-ed. **Vendor-credit context**: the candidate's closest block ancestor text (first 200 chars), or the 80 chars before a text match, contains (i) one of `designed by`, `developed by`, `powered by`, `website by`, `site by`, `web design`, `webdesign`, `erstellt von`, `umsetzung`, `réalisation`, `créé par`, `diseñado por`, `desarrollado por`, `realizzato da`, `sviluppato da`, `desenvolvido por`. Extractors apply no ranking and no site-level knowledge; own-domain and listing comparisons happen in section 7.

**JSON-LD** (`dom.py`): every `<script type="application/ld+json">` block up to 200,000 chars, `json.loads`, failures ignored. Walk including `@graph`, depth at most 12, at most 5,000 nodes. Skip any node whose `@type` includes `Person` and everything under the keys `author`, `creator`, `review`, `reviews`, `comment`. Collected: `email`, `telephone`, `contactPoint[].email/telephone`, `sameAs`, and `name`/`legalName`/`alternateName` (for the guard). `faxNumber` is ignored.

### 6.1 Emails (`extract/emails.py`, `extract/email_filters.py`)

Sources, in this order:

1. **mailto**: `href` beginning with `mailto:` (case-insensitive, leading whitespace trimmed). Percent-decode once, cut at the first `?`, split on `,` and `;`.
2. **Cloudflare-protected**: attribute `data-cfemail="<hex>"` and hrefs containing `/cdn-cgi/l/email-protection#<hex>`. Scheme: the hex string is a byte sequence; the first byte is a key; each following byte XOR the key is one byte of the address; decode the result as UTF-8. Accept only valid hex of even length, 6 to 512 chars.
3. **JSON-LD** `email` values (a leading `mailto:` removed), and microdata `itemprop="email"` (content attribute or text).
4. **Attributes**: `data-email`, `data-mail`, the pair `data-user` + `data-domain` (joined with `@`), and `content` of `<meta>` whose `name`/`property` is `email`, `og:email`, `business:contact_data:email` or `reply-to`.
5. **Visible text, two passes.** Pass A scans the spaced flattening. Pass B scans the joined flattening. A pass-B hit is discarded when any pass-A address is a substring of it (it is then just a glued copy, such as `emailinfo@site.comphone`); otherwise it is a genuinely split address and is kept after the repairs below. HTML comments and hidden decoy elements are already gone (section 0).
6. **De-obfuscated text**: a copy of the spaced text with these replacements, then scanned:
   - fullwidth `＠` to `@`, `．` and `。` to `.`;
   - bracketed forms, any of `[] () {} <>`, optional inner spaces, case-insensitive: `at`, `ät`, `@`, `arobase`, `arroba`, `chiocciola` to `@`; `dot`, `punkt`, `point`, `punto`, `ponto`, `.` to `.`; spaces around the bracket removed;
   - bare words ` at ` and ` dot ` are accepted only under the **full-match guard**: the pattern `<local> at <label>( dot <label>)+` must, after substitution and space removal, full-match the validation pattern with a public suffix, **and** either an email label (`email`, `e-mail`, `mail`, `correo`, `courriel`, `ইমেইল`, followed by `:` or `-`) ends within 30 chars before it or the region is the whole text line. "Look at example dot com" is not an address.

**Length guards** (no quadratic regex behaviour): text scanned per page is capped at 1,500,000 chars; whitespace-delimited tokens longer than 320 chars are removed before scanning; the scan pattern uses only bounded, non-nested quantifiers (`[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,255}`) and every hit is then validated by full match; at most 200 candidates per page.

**Repairs** (text and de-obfuscated sources only, before validation):

- R1 glued TLD garbage: if the last label is not a public suffix, cut it at the first lower-to-upper case boundary of the original text (`site.comPhone` gives `site.com`); if there is none, cut to the longest prefix of at least 2 letters that is a public suffix (`.comtel` gives `.com`). Apply only when the full label is not itself valid (`.company` is left alone).
- R2 fused numeric prefix: a local part starting with 6 or more digits followed by a letter loses the digit run (`01712345678info@` gives `info@`), if at least 2 chars remain.

**Validation**: lower-case; total length 6 to 254; local part 1 to 40 chars of `[a-z0-9._%+-]`, not starting or ending with `.`, no `..`; domain converted to A-labels, at least 2 labels of `[a-z0-9-]{1,63}`, no leading `www.`; the domain must have a public suffix in the snapshot and a non-empty registrable part. Non-ASCII local parts are dropped.

**Junk filters** (all applied; each increments a named DEBUG counter):

| Id | Drop when | Example dropped | Must be kept |
|---|---|---|---|
| F1 asset | the address ends with `.` + one of `png jpg jpeg gif svg webp avif bmp ico tiff css js mjs map json xml woff woff2 ttf eot otf pdf zip mp4 webm mp3 php html htm` | `logo@site.png` | `info@site.com` |
| F2 retina | the domain starts with `<digit>x.` or `<digit>.<digit>x.` | `hero@2x.jpg`, `icon@3x.io` | `team@2xu.com` |
| F3 hex id | the local part without `. - _` contains a run of 20+ hex chars, is 16+ chars of only hex, or is UUID-shaped | `a1b2c3d4e5f6a7b8c9d0e1f2@o1.ingest.sentry.io` | `cafe2020@site.com` |
| F4 placeholder (exact match of the local part) | `you your youremail your-email your.email your_email yourname your.name name firstname lastname firstname.lastname first.last user username example test testing sample demo john.doe jane.doe johndoe janedoe max.mustermann erika.mustermann jean.dupont mario.rossi nombre tuemail tucorreo votreemail ihremail xxx xxxx abc asdf foo bar null none undefined nobody noreply no-reply no_reply donotreply do-not-reply mailer-daemon postmaster hostmaster abuse bounce bounces` | `yourname@gmail.com`, `noreply@site.com` | `mail@site.com`, `email@site.com`, `info@site.com` |
| F5 blocked domain (**suffix** match: equal, or ends with `.` + entry) | starter list below | `x@sentry.wixpress.com` | `info@myexample.com` |
| F6 shape | local part of 1 char; local part all digits unless the domain is `qq.com` | `1234567@site.com` | `12345@qq.com` |

F5 starter list (`data/blocked_email_domains.txt`): `example.com example.org example.net example.edu test.com domain.com domain.tld yourdomain.com your-domain.com yourcompany.com yoursite.com mysite.com website.com sitename.com company.com email.com address.com sample.com acme.com localhost invalid sentry.io wixpress.com wix.com squarespace.com shopify.com wordpress.com wordpress.org weebly.com webflow.com jimdo.com godaddy.com secureserver.net elementor.com themeforest.net envato.com bootstrapmade.com colorlib.com templatemo.com html5up.net google.com googleapis.com gstatic.com googleusercontent.com doubleclick.net cloudflare.com amazonaws.com cloudfront.net w3.org schema.org gravatar.com apple.com facebook.com instagram.com twitter.com x.com linkedin.com youtube.com mailchimp.com list-manage.com sendgrid.net mailgun.org formspree.io typeform.com jotform.com`. An entry is ignored when it equals the crawled site's own registrable domain (applied in section 7, which knows the site).

**Classification flags** (set in section 7):

- `ROLE`: split the local part on `. _ - +`, strip trailing digits from the first token; flag when that token, or the whole local part without separators, is in `data/role_locals.txt`. Starter list: `info contact contacts hello hi office admin administration sales support help service customerservice customercare care enquiries enquiry inquiries inquiry mail email post team booking bookings reservations reservation orders order billing accounts accounting finance invoice invoices hr jobs careers career recruitment marketing press media pr news newsletter webmaster web it tech legal privacy dpo gdpr compliance security reception frontdesk general feedback shop store partners business corporate management kontakt buero verwaltung vertrieb verkauf bestellung bewerbung empfang praxis kanzlei zentrale anfrage anfragen rezeption accueil commercial secretariat direction compta comptabilite commande commandes contacto ventas administracion atencion hola reservas pedidos recepcion comercial soporte contatti segreteria amministrazione commerciale vendite prenotazioni ordini assistenza direzione contato vendas atendimento financeiro suporte geral`. The subset `legal privacy dpo gdpr compliance security webmaster` is also the **compliance inbox** set used by ranking.
- `FREE_MAIL`: the domain is in `data/free_mail.txt` (exact), or its site label is `yahoo`, `hotmail`, `outlook`, `live` or `gmx` under any suffix. Starter list: `gmail.com googlemail.com ymail.com rocketmail.com msn.com aol.com icloud.com me.com mac.com proton.me protonmail.com pm.me gmx.net web.de t-online.de freenet.de mail.com zohomail.com yandex.ru yandex.com mail.ru bk.ru list.ru inbox.ru qq.com 163.com 126.com sina.com naver.com daum.net hanmail.net orange.fr wanadoo.fr free.fr laposte.net sfr.fr libero.it virgilio.it tiscali.it alice.it tin.it uol.com.br bol.com.br terra.com.br sapo.pt rediffmail.com btinternet.com sky.com comcast.net verizon.net att.net sbcglobal.net bellsouth.net cox.net tutanota.com tuta.io fastmail.com hey.com`.
- `DISPOSABLE`: suffix match against `data/disposable_domains.txt`. Starter list: `mailinator.com guerrillamail.com guerrillamail.net sharklasers.com grr.la 10minutemail.com 10minutemail.net tempmail.com temp-mail.org tempmail.net tmpmail.org tmpmail.net throwawaymail.com yopmail.com yopmail.fr trashmail.com trashmail.de getnada.com nada.email maildrop.cc dispostable.com fakeinbox.com mailnesia.com mintemail.com mohmal.com emailondeck.com tempr.email discard.email spamgourmet.com mytemp.email moakt.com tempail.com burnermail.io mailcatch.com inboxkitten.com getairmail.com spam4.me mailsac.com harakirimail.com`.
- `OWN_DOMAIN`: the email's registrable domain equals `site_domain` or `input_domain`.

Dedup is by the lower-cased address. Plus-tags and Gmail dots are left as written.

### 6.2 Phones (`extract/phones.py`)

**Regions.** `regions` = `hints.country_code`, then the ccTLD region of the site, without duplicates or `None`. ccTLD region: the last label of the site's public suffix, upper-cased, when it is in `phonenumbers.SUPPORTED_REGIONS`; `uk` maps to `GB`; the generically used ccTLDs `io co ai me tv cc fm ly to gg sh ws nu` give none. With no region only international-format numbers can be found.

**Sources:**

1. `tel:` and `callto:` hrefs: remove the scheme, percent-decode, cut at the first `;`, `,` or `?`.
2. WhatsApp links (parsed by the socials rule in 6.3): the number as `+<digits>`.
3. JSON-LD `telephone` and microdata `itemprop="telephone"`.
4. Text: `phonenumbers.PhoneNumberMatcher(text, region, leniency=Leniency.VALID)` over the pre-filtered spaced text, once per region in order, plus once with region `None`.

**Pre-filters on the text** (matched spans are replaced by spaces of equal length; Unicode decimal digits such as Bengali `০-৯` are mapped to ASCII first):

- dates and times: `d{1,2}[./-]d{1,2}[./-]d{2,4}`, ISO `dddd-dd-dd`, `d{1,2}:dd`, year ranges `(19 or 20)dd - (19 or 20)dd`;
- decimals with 4+ fraction digits (coordinates), dotted quads, and numbers adjacent to a currency sign or code (`€ $ £ ৳ Tk BDT USD EUR GBP`);
- a number starting within 30 chars after one of these labels (whole word, case-insensitive): `VAT`, `VAT No`, `VAT ID`, `USt-IdNr`, `UStID`, `Steuernummer`, `St.-Nr`, `HRB`, `HRA`, `Handelsregister`, `TVA`, `SIRET`, `SIREN`, `RCS`, `NIF`, `CIF`, `P.IVA`, `Partita IVA`, `Codice Fiscale`, `CNPJ`, `CPF`, `NIPC`, `KvK`, `BTW`, `CVR`, `ABN`, `ACN`, `EIN`, `TIN`, `BIN`, `GSTIN`, `DUNS`, `IBAN`, `BIC`, `SWIFT`, `Account No`, `A/C`, `Konto`, `Trade License`, `License No`, `Reg No`, `Registration No`, `Company No`, `Order No`, `Invoice`, `ISBN`, `PO Box`, `P.O. Box`, `Postfach`, `PLZ`, `ZIP`, `Fax`, `Telefax`.

**Acceptance:**

- A1 (href, WhatsApp, structured): parse with no region first, then with each region in order; accept the first parse for which `is_valid_number` is true. Possible-but-invalid numbers are dropped.
- A2 (text): a match written in international form (`+`) is accepted when valid. A national-form match is accepted only when valid for its region **and** at least one holds: the region is `hints.country_code`; a phone label ends within 40 chars before it (`tel telephone phone call mobile mob cell hotline whatsapp fon telefon tél teléfono telefono telefone móvil cel ফোন মোবাইল হটলাইন ☎ 📞`), which also sets `labelled`; or the same E.164 was produced by an A1 source anywhere on the site (checked in aggregation). A national-form match that rests only on the ccTLD region is dropped.
- A3: a page yielding more than 15 distinct text-only numbers is treated as a list page; keep only its A1 and labelled numbers. At most 50 candidates per page.

**Output**: E.164 via `format_number(n, E164)`, extension dropped. Because the key is E.164, the national and international spellings of one number fold into one contact. When a string parses differently under two regions, the first region in order wins.

### 6.3 Socials (`extract/socials.py`, `extract/social_rules.py`)

**Sources:** (1) `<a href>` (`ANCHOR`, carries `from_href` and footer flags); (2) JSON-LD `sameAs` (`JSONLD`); (3) `<link rel="me" href>` and `<meta name="twitter:site" content="@handle">` (`META`); (4) a bounded raw pass over the first 1,500,000 chars of HTML, with `\/` unescaped, for `https?://` URLs of at most 200 chars on a platform host (`RAW_HTML`, no href or footer flag). GitHub is taken from anchors only.

**Common steps before the platform rule:** resolve to an absolute http(s) URL; unwrap redirectors at most twice (`l.facebook.com/l.php?u=`, `lm.facebook.com/l.php?u=`, `facebook.com/l.php?u=`, `l.instagram.com/?u=`, `google.com/url?q=` or `url=`, `youtube.com/redirect?q=`); short links that cannot be resolved offline are rejected (`t.co`, `youtu.be`, `pin.it`, `vm.tiktok.com`, `vt.tiktok.com`, `fb.me`); lower-case the host and strip `www. m. mobile. web. touch. mbasic.`; percent-decode the path; drop query and fragment unless the rule reads them; strip the trailing slash. A URL with segments beyond the profile root is a **content link** and is rejected unless the extra segment is in the rule's tab list. Handles are lower-cased except YouTube channel ids.

| Platform | Hosts | Accepted form and handle rule | Rejected first segments / forms | Canonical URL |
|---|---|---|---|---|
| `LINKEDIN` | `linkedin.com`, `<cc>.linkedin.com` | `/company/<slug>`, `/school/<slug>`, `/showcase/<slug>`; slug 1-100 of `[a-z0-9._%-]`; tabs `about posts jobs people life` | `in pub` (personal profiles), `sharing share shareArticle feed pulse jobs login signup authwall checkpoint uas groups events learning help legal` | `https://www.linkedin.com/company/<slug>` (or `school`, `showcase`) |
| `FACEBOOK` | `facebook.com`, `fb.com`, `<ll>-<cc>.facebook.com` | `/<handle>` with `[a-z0-9.]{5,50}`; `/profile.php?id=<digits>`; `/people/<name>/<digits>`; `/pages/<name>/<digits>`; `/p/<slug>`; `/pg/<handle>`; tabs `about reviews photos videos services shop community menu` | `sharer sharer.php share share.php dialog plugins tr login login.php l.php events groups watch marketplace gaming hashtag help policies privacy legal terms ads business photo photo.php photos video videos story.php permalink.php media notes home.php recover reg r.php`, any other `*.php` | `https://www.facebook.com/<handle>`; id forms `https://www.facebook.com/profile.php?id=<digits>`; `https://www.facebook.com/p/<slug>` |
| `INSTAGRAM` | `instagram.com`, `instagr.am` | `/<handle>` with `[a-z0-9._]{1,30}`; `/_u/<handle>`; tabs `reels tagged` | `p reel reels tv explore accounts stories direct about developer legal privacy terms share web api oauth challenge directory tags locations` | `https://www.instagram.com/<handle>` |
| `X` | `x.com`, `twitter.com` | `/<handle>` with `[a-z0-9_]{1,15}`; legacy `/#!/<handle>`; tabs `with_replies media` | `intent share home search hashtag i explore login signup settings messages notifications compose tos privacy about download account widgets oauth`; `/<handle>/status/...` | `https://x.com/<handle>` |
| `YOUTUBE` | `youtube.com` | `/@<handle>` with 3-30 of letters, digits, `. _ -`; `/channel/UC` + 22 of `[A-Za-z0-9_-]` (case kept); `/c/<name>`; `/user/<name>`; tabs `featured videos about streams shorts playlists community` | `watch embed playlist shorts results feed redirect live v e hashtag t account premium gaming`; a bare `/<name>` | `https://www.youtube.com/@<handle>`, or the `channel`, `c`, `user` form |
| `TIKTOK` | `tiktok.com` | `/@<handle>` with `[a-z0-9._]{2,24}` | anything not starting with `@`; `/@<handle>/video/...` | `https://www.tiktok.com/@<handle>` |
| `PINTEREST` | `pinterest.com`, `<cc>.pinterest.com`, `pinterest.<suffix>` (`de fr es it pt ch at se dk ie ca jp ph nz cl co.uk com.au com.mx co.kr`) | `/<handle>` with `[a-z0-9_]{3,30}`; board paths below it reduce to the profile | `pin pins search explore ideas login signup oauth business about _ today topics categories settings password source offsite resource discover videos shopping` | `https://www.pinterest.com/<handle>` |
| `WHATSAPP` | `wa.me`, `api.whatsapp.com`, `web.whatsapp.com`; scheme `whatsapp://send` | `wa.me/<digits>` or `?phone=<digits>`: strip `+`, spaces, a leading `00`; 7-15 digits and `+<digits>` valid per `phonenumbers`. Also `wa.me/message/<code>` with `[A-Z0-9]{8,24}` (no phone candidate) | `chat.whatsapp.com` (group invites), `whatsapp.com/channel/...`, `wa.me/qr/...` | `https://wa.me/<digits>` or `https://wa.me/message/<code>` |
| `TELEGRAM` | `t.me`, `telegram.me`, `telegram.dog` | `/<handle>` with `[a-z][a-z0-9_]{3,31}`; `/s/<handle>` | `joinchat share addstickers addemoji addtheme proxy socks setlanguage iv c login confirmphone invoice boost m`; anything starting with `+`; `/<handle>/<number>` | `https://t.me/<handle>` |
| `THREADS` | `threads.net`, `threads.com` | `/@<handle>` with `[a-z0-9._]{1,30}` | anything not starting with `@`; `/@<handle>/post/...` | `https://www.threads.com/@<handle>` |
| `GITHUB` | `github.com` only | `/<owner>` with `[a-z0-9]` then up to 38 of `[a-z0-9-]`, no `--`, not ending in `-`; `/orgs/<owner>`; repository paths reduce to the owner | `login join signup features pricing about contact enterprise marketplace explore topics collections trending sponsors settings notifications search apps site security customer-stories readme new issues pulls codespaces organizations share` | `https://github.com/<owner>` |

Handles may not start or end with `.` where `.` is allowed. A handle equal to the platform's own name (`facebook.com/facebook`) is rejected.

**Site-builder vendor handles.** Drop a candidate whose handle (separators removed) is in `data/vendor_handles.txt` unless the handle equals or is contained in the site label. Starter list: `wix wixcom shopify wordpress wordpressdotcom squarespace webflow weebly godaddy jimdo elementor elemntor wpengine bluehost hostinger strikingly site123 carrd hubspot mailchimp google youtube facebook instagram twitter linkedin tiktok pinterest github whatsapp telegram cloudflare automattic themeforest envato twbs getbootstrap fontawesome jquery yoast woocommerce canva linktree`.

## 7. Ranking, confidence and `is_official` (`rank.py`)

```python
def rank_contacts(emails, phones, socials, *, site: SiteContext, threshold: float) -> tuple[Contact, ...]
        # SiteContext(site_domain, input_domain, hints: ListingHints, regions: tuple[str, ...])
```

**Aggregation.** Group candidates by key: email address; phone E.164; social `(platform, canonical URL)`. A contact's evidence is the union of its sightings across pages.

**Similarity.** `norm(s)`: NFKD, drop combining marks, casefold, keep only `[a-z0-9]`. `sim(a, b) = difflib.SequenceMatcher(None, a, b).ratio()`. `relation(a, b)` is `equal` when `a == b` (non-empty); `similar` when the shorter has 4+ chars and is contained in the longer, or `sim >= 0.75`; else `none`. The comparison keys of a site are: the site labels of `site_domain` and `input_domain`, the listing name's tokens joined (section 5 tokens), and each name token of 5+ chars. A value's relation to the site is the best relation over all keys.

**Raw score `R = P + L + T`** (integers):

| Part | Component | Points |
|---|---|---|
| P, pages | sum of page weights over the distinct pages where the contact was seen: `home` 4, `contact` 5, `legal` 4, `about` 2, `other` 1 | capped at 8 |
| L, markup | any sighting `from_href` | +2 |
| | any sighting `in_footer` | +2 |
| | any sighting `in_structured` | +1 |
| T, email | `OWN_DOMAIN` | +5 |
| | not own domain and the local part is `equal`/`similar` to the site | +3 |
| | `ROLE` and not a compliance inbox | +1 |
| | compliance inbox | -2 |
| | `FREE_MAIL` | -1 |
| | third-party domain: not own, not free-mail, and the email's site label has relation `none` to the site | -4 |
| | `DISPOSABLE` | -6 |
| T, phone | E.164 equals `hints.phone_e164` | +6 |
| | the number's region is in `regions` | +2 |
| | `regions` is non-empty and the number's region is not in it (foreign number) | -3 |
| T, social | handle relation to the site `equal` | +5 |
| | handle relation `similar` | +3 |
| | seen only via `RAW_HTML` | -3 |
| | `WHATSAPP` with a number: the phone rows apply instead of the handle rows | |
| T, any kind | every sighting is `in_credit`, and (for emails) not `OWN_DOMAIN` | -10 |

**Mapping to 0..1:** `confidence = round(1 / (1 + exp(-(R - 5) / 2)), 2)`. The midpoint 5 and scale 2 are named constants in `rank.py`, not settings, because `official_confidence_threshold` is calibrated against them. Reference values: R=-1 gives 0.05, 0 gives 0.08, 2 gives 0.18, 3 gives 0.27, 4 gives 0.38, 5 gives 0.50, 6 gives 0.62, 7 gives 0.73, 8 gives 0.82, 10 gives 0.92, 12 gives 0.97, 14 gives 0.99, 18 gives 1.00. With the default threshold 0.6, "official-grade" means `R >= 6`.

Worked examples (site `rahimmotors.com.bd`, listing "Rahim Motors", BD):

| Contact and evidence | P | L | T | R | Confidence |
|---|---|---|---|---|---|
| `info@rahimmotors.com.bd`, mailto in the footer, on home and contact | 8 | 4 | +5 +1 | 18 | 1.00 |
| `rahimmotors@gmail.com`, plain text, contact page only | 5 | 0 | -1 +3 | 7 | 0.73 |
| `someone@gmail.com`, mailto, contact page only | 5 | 2 | -1 | 6 | 0.62 |
| `john1987@gmail.com`, plain text, one `other` page | 1 | 0 | -1 | 0 | 0.08 |
| `hello@pixelstudio.io`, footer mailto on every page, "Website by" credit | 8 | 4 | +1 -4 -10 | -1 | 0.05 |
| Listing phone as a `tel:` link on the homepage | 4 | 2 | +6 +2 | 14 | 0.99 |
| National-format number, unlabelled text, one `other` page | 1 | 0 | +2 | 3 | 0.27 |
| Instagram `rahimmotors`, footer anchor on home and about | 6 | 4 | +5 | 15 | 0.99 |
| Facebook page with an unrelated handle, raw HTML only, homepage | 4 | 0 | -3 | 1 | 0.12 |

**Order and tie-breaking.** Within a kind (and, for socials, within a platform) sort by: `R` descending; number of distinct pages descending; first-seen index ascending (crawl queue order, then document order); value ascending. Output order of `WebsiteProfile.contacts`: emails, then phones, then socials grouped by platform in `SocialPlatform` declaration order.

**`is_official`.** True for exactly the first contact of each kind (emails, phones) and of each social platform, and only if its rounded confidence is at or above `official_confidence_threshold` and it is not `DISPOSABLE`. Weak evidence therefore yields no official contact at all, instead of promoting whatever came first.

**Caps.** `contacts_max_per_kind` (10) emails, 10 phones, `socials_max_per_platform` (3) per platform, applied after sorting. `sources`: at most 10 page URLs, ordered by page weight descending then crawl order.

**Flags.** Emails: `OWN_DOMAIN`, `ROLE`, `FREE_MAIL`, `DISPOSABLE` (6.1). All kinds: `FROM_HREF`, `IN_FOOTER`, `ON_HOMEPAGE` (any sighting with `is_homepage`), `ON_CONTACT_PAGE` (any sighting with `page_kind == PageKind.CONTACT`). Phones (and WhatsApp numbers): `LISTING_MATCH` when the E.164 equals `hints.phone_e164`. `MX_OK` / `MX_FAIL` are added later (11.3).

## 8. PhoneNormalizer (`phone.py`)

`LibPhoneNormalizer.normalize(raw, default_region) -> PhoneNumber | None`, pure, used for the listing phone and inside 6.2.

1. Trim; remove a leading `tel:`; map Unicode decimal digits to ASCII. Return `None` if longer than 40 chars or fewer than 5 digits.
2. `phonenumbers.parse(raw, default_region)`. On `NumberParseException` with no region and a leading `00`, retry with `00` replaced by `+`. Still failing: `None`.
3. `is_possible_number` false: `None`. Set `extension = None`.
4. `is_valid = is_valid_number(n)`; `e164 = format_number(n, E164)`; `national = format_number(n, NATIONAL)`; `country_code = region_code_for_number(n)`. When that is `None` or `"001"` (non-geographic numbers), use `default_region`; if that is also `None`, return `None`.
5. `line_type` from `number_type(n)` when valid, else `UNKNOWN`:

| `PhoneNumberType` | `PhoneLineType` | | `PhoneNumberType` | `PhoneLineType` |
|---|---|---|---|---|
| `FIXED_LINE` | `FIXED_LINE` | | `SHARED_COST` | `SHARED_COST` |
| `MOBILE` | `MOBILE` | | `VOIP` | `VOIP` |
| `FIXED_LINE_OR_MOBILE` | `FIXED_OR_MOBILE` | | `UAN` | `UAN` |
| `TOLL_FREE` | `TOLL_FREE` | | `PAGER` | `PAGER` |
| `PREMIUM_RATE` | `PREMIUM_RATE` | | `PERSONAL_NUMBER`, `VOICEMAIL`, `UNKNOWN` | `UNKNOWN` |

A possible-but-invalid number is returned with `is_valid=False` (library metadata lags new ranges; the listing phone must not be lost). The extractors in 6.2 are stricter and require validity.

## 9. DomainVerifier (`verify.py`)

```python
class DnsDomainVerifier:                                 # implements domain.ports.DomainVerifier
    def __init__(self, settings, clock: Clock, *, resolver: MxResolver | None = None)
    async def check_mail_domain(self, domain: str) -> tuple[CheckOutcome, EmailHost | None]
class MxResolver(Protocol):                              # default wraps dns.asyncresolver.Resolver
    async def query(self, name: str, rdtype: str) -> Sequence[Rdata]      # raises dnspython exceptions
```

Default resolver: `dns.asyncresolver.Resolver()` (system name servers), `timeout=3.0`, `lifetime=dns_timeout_s` (5.0). **DNS only; no SMTP connection of any kind is ever opened.**

1. Normalise: lower-case, strip a trailing dot, A-labels. Not a valid DNS name with a public suffix: `(CheckOutcome(True, False, None, "syntax: invalid domain"), None)`, no query.
2. Domain in the free-mail list: `(CheckOutcome(True, True, True, "known: free-mail provider"), OTHER)`, no query.
3. Query `MX`, then map:

| DNS result | `succeeded` | `valid` | `exists` | `reason` | `EmailHost` |
|---|---|---|---|---|---|
| MX records with a usable exchange | True | True | True | `mx: <n> records` | by pattern below |
| Null MX (RFC 7505: one record, exchange `.`), or every exchange is `.`/`localhost` | True | True | False | `mx: null mx` | `NONE` |
| `NoAnswer`, then an `A` or `AAAA` record exists (implicit MX, RFC 5321 section 5.1) | True | True | True | `mx: implicit (address record)` | `OTHER` |
| `NoAnswer`, and neither `A` nor `AAAA` | True | True | False | `mx: no mx or address record` | `NONE` |
| `NXDOMAIN` | True | True | False | `dns: nxdomain` | `NONE` |
| Timeout / `LifetimeTimeout` | **False** | None | None | `dns: timeout` | `None` |
| `NoNameservers` (SERVFAIL, REFUSED), any other `DNSException`, `OSError` | **False** | None | None | `dns: servfail` / `dns: error` | `None` |

If the address fallback itself times out or fails, the result is the failure row, not "no mail". The implicit-MX case is reported as existing but is distinguishable by its `reason`; exchanges are never resolved or probed.

**`EmailHost` by MX exchange** (lower case, trailing dot removed, suffix match; records taken in preference order, first vendor match wins, no match gives `OTHER`):

| Host | Exchange suffixes |
|---|---|
| `GOOGLE_WORKSPACE` | `.google.com`, `.googlemail.com`, `.psmtp.com` |
| `MICROSOFT_365` | `.mail.protection.outlook.com`, `.outlook.com`, `.mx.microsoft`, `.mail.eo.outlook.com`, `.partner.outlook.cn` |
| `ZOHO` | `.zoho.com`, `.zoho.eu`, `.zoho.in`, `.zoho.com.au`, `.zoho.jp`, `.zohomail.com` |

**Cache and concurrency.** In-memory, per domain, time from `Clock`: concluded results (`succeeded=True`) live `mx_cache_ttl_s` (86,400 s); failures live `mx_failure_cache_ttl_s` (300 s) so a resolver outage is retried soon and never frozen as an answer. At most 10,000 entries, least recently used evicted. Concurrent calls for one domain share one in-flight task. A semaphore of `dns_concurrency` (8) bounds parallel lookups.

## 10. Tech and pixel detection (`tech.py`)

```python
def detect_tech(pages: Sequence[ParsedPage], *, homepage_final_url: str | None,
                headers: Sequence[tuple[str, str]] = ()) -> TechProfile
```

Our own rule table: plain substring checks on the first 1,000,000 chars of each page's HTML (script `src`, inline script text, meta tags, markup), plus header and cookie-name checks when headers are available (section 17, CCR-1; with no headers every row still has HTML-only signals). **It reports tags installed in the page source, not live campaigns or spend.** Tags injected by a tag manager are invisible in unrendered HTML; a `googletagmanager.com/gtm.js` container alone proves no pixel.

CMS: each signal scores 2 (strong, **bold**) or 1. Scores are summed over all crawled pages; the CMS with the highest total of at least 2 wins, ties by the order below. No signature gives `cms=None` (unknown or custom); `OTHER` means a different known system was positively identified.

| `Cms` | Signals |
|---|---|
| `WORDPRESS` | **meta generator starts with `WordPress`**; **`/wp-content/`**; **`/wp-includes/`**; `rel="https://api.w.org/"`; `/wp-json/`; `_wpemojiSettings`; class `wp-block-`; cookie prefix `wordpress_` or `wp-settings-`; header `x-pingback` |
| `SHOPIFY` | **`cdn.shopify.com`**; **`Shopify.theme`**; **`window.Shopify`**; `myshopify.com`; meta `shopify-checkout-api-token`; meta `shopify-digital-wallet`; cookies `_shopify_y`, `_shopify_s`; headers `x-shopify-stage`, `x-shopid` |
| `WIX` | **meta generator `Wix.com Website Builder`**; **`static.wixstatic.com`**; **`static.parastorage.com`**; `wixBiSession`; `wix-thunderbolt`; `id="SITE_CONTAINER"`; header `x-wix-request-id` |
| `SQUARESPACE` | **meta generator `Squarespace`**; **`Static.SQUARESPACE_CONTEXT`**; **`static1.squarespace.com`**; `squarespace-cdn.com`; `assets.squarespace.com`; `<!-- This is Squarespace. -->`; cookie `crumb`; header `server: Squarespace` |
| `WEBFLOW` | **meta generator `Webflow`**; **`data-wf-site`**; **`data-wf-page`**; `website-files.com`; `uploads-ssl.webflow.com`; `w-webflow-badge` |
| `OTHER` | **meta generator naming `Joomla`, `Drupal`, `TYPO3`, `PrestaShop`, `Magento`, `Ghost`, `Weebly`, `Jimdo`, `Duda`, `GoDaddy`, `Hugo`, `Blogger`**; `Drupal.settings`; `/sites/default/files/`; `/components/com_`; `typo3temp`; `cdn2.editmysite.com`; `assets.jimstatic.com`; `img1.wsimg.com`; `irp.cdn-website.com`; header `x-generator`; header `x-drupal-cache` |

Pixels: one signal is enough; the result is the union over all crawled pages.

| `Pixel` | Signals |
|---|---|
| `META` | `fbevents.js`; `fbq('init'` or `fbq("init"`; `facebook.com/tr?id=`; cookie `_fbp`. (`connect.facebook.net/.../sdk.js` alone is the social SDK, not the pixel.) |
| `GOOGLE_ADS` | `gtag/js?id=AW-`; `'AW-` or `"AW-` followed by 8-12 digits; `googleadservices.com/pagead/conversion`; `google_conversion_id`; `googleads.g.doubleclick.net/pagead/viewthroughconversion` |
| `GOOGLE_ANALYTICS` | `google-analytics.com/analytics.js`; `google-analytics.com/ga.js`; `gtag/js?id=G-`; `gtag/js?id=UA-`; `'G-` or `"G-` followed by 8-12 of `[A-Z0-9]`; `UA-` + 4-10 digits + `-` + 1-4 digits; `ga('create'`; cookies `_ga`, `_gid` |
| `BING_ADS` | `bat.bing.com/bat.js`; `bat.bing.com/action/0?ti=`; `window.uetq`; cookies `_uetsid`, `_uetvid` |
| `LINKEDIN_INSIGHT` | `snap.licdn.com/li.lms-analytics/insight.min.js`; `_linkedin_partner_id`; `_linkedin_data_partner_ids`; `px.ads.linkedin.com/collect` |
| `TIKTOK` | `analytics.tiktok.com/i18n/pixel/`; `ttq.load(`; `TiktokAnalyticsObject`; cookie `_ttp` |

- `mobile_friendly`: homepage has `<meta name="viewport">` whose content contains `width=device-width` (case-insensitive): `True`. Viewport meta missing or with a fixed width: `False`. No homepage HTML: `None`.
- `https`: `True` when the homepage's final URL is `https`; `False` when it could only be fetched over `http`; `None` when no homepage was fetched.

Tech is always computed (it costs string checks on HTML already in memory); `JobSpec.detect_tech` is honoured by the orchestrator and export, because the profile is cached across jobs.

## 11. Assembling `WebsiteProfile` (`assemble.py`)

### 11.1 Fields

| Field | Value |
|---|---|
| `domain` | `input_domain` (4.2), lower case, no `www.` |
| `enrich_mode` | the `mode` argument of `crawl` (never `OFF`) |
| `start_url` | seed variant 1, `https://<H>/` (the normalised input when the URL was unusable) |
| `final_url` | the homepage's final URL after redirects and rendering; `None` when no homepage was obtained |
| `fetch_status` | 11.2 |
| `pages_crawled` | pages whose HTML reached the extractors |
| `title` | homepage `<title>`, else `og:title`; whitespace collapsed, max 300 chars; `None` if absent or empty |
| `description` | homepage `<meta name="description">`, else `og:description`; collapsed, max 500 chars; else `None` |
| `contacts` | output of section 7; `()` when nothing was found, nothing was fetched, or `mismatch` |
| `tech` | section 10; `None` when no page was obtained or `mismatch` |
| `mismatch` | section 5 |
| `email_host` | `None` from the crawler; set in 11.3 |
| `error` | `None` only when the crawl reached a natural end (4.7 table). Otherwise the first applicable of: mismatch text; `blocked: ...`; `budget: ...`; `redirect: social profile`; the homepage's fetch error |
| `crawled_at` | `clock.now()` when the profile is built |

### 11.2 `fetch_status`: best fetch wins

Take the status of every attempt in the crawl (seed variants, pages, renders; a CSR page whose render failed contributes the render's failure status, 4.8) and return the first one present in this order:

`RENDERED` > `HTTP` > `TOO_LARGE` > `BLOCKED` > `BUDGET_EXHAUSTED` > `TIMEOUT` > `SSL_ERROR` > `DNS_ERROR` > `NON_HTML` > `UNSAFE_TARGET` > `ERROR`

Successes outrank failures; among failures the most specific and actionable comes first. A profile can therefore be `HTTP` with a non-null `error` (for example blocked on the third page): the data is real and the limitation is recorded. If the budget ran out before any attempt, the status is `BUDGET_EXHAUSTED`.

### 11.3 Applying mail-domain checks

Per the pipeline in 01 section 6, the orchestrator calls `DomainVerifier` for each distinct email domain after the crawl. The result is folded back with a pure function, exposed as the port `MailCheckApplier` (01 §4.4) by `DefaultMailCheckApplier`, which holds `official_confidence_threshold`:

```python
def apply_mail_checks(profile: WebsiteProfile,
                      checks: Mapping[str, tuple[CheckOutcome, EmailHost | None]],
                      *, threshold: float) -> WebsiteProfile
```

1. For each email contact whose domain is in `checks`: remove existing `MX_OK`/`MX_FAIL`; add `MX_OK` when `succeeded and exists is True`; add `MX_FAIL` when `succeeded and (exists is False or valid is False)`; add **nothing** when `not succeeded`.
2. Stable-partition the emails: those without `MX_FAIL` first, relative order kept. `confidence` is never changed (the function stays lossless and idempotent).
3. Recompute `is_official` for emails: true only for the first email, and only if it has no `MX_FAIL`, is not `DISPOSABLE`, and its confidence is at or above the threshold.
4. `email_host` = the host from the check of the first email's domain when that check succeeded; otherwise `None`. No email contacts: `None`. (`EmailHost.NONE` means "checked, cannot receive mail"; `None` means "not known".)

Addresses with `MX_FAIL` are kept and flagged, not deleted.

### 11.4 Listing website classification (`classify.py`)

`DefaultWebsiteClassifier` implements the port `WebsiteClassifier` (01 §4.4), pure:

- `registrable_domain(url_or_host)` is `urls.registrable_domain` (section 0), so the orchestrator's cache key equals `WebsiteProfile.domain`.
- `classify(url)`: `None` or blank → `NONE`; fails `normalise_url` (1.1, no DNS) or has no registrable domain → `INVALID`; host is a social platform host of 6.3 → `SOCIAL_ONLY`; registrable domain is in `data/directory_hosts.txt` (starter list: `yelp.com tripadvisor.com foursquare.com yellowpages.com yell.com linktr.ee booking.com zomato.com justdial.com sulekha.com`, suffix match) → `DIRECTORY`; otherwise `SITE`.

## 12. File layout and public exports

Every file stays under about 300 lines; split further rather than grow.

| File | Responsibility |
|---|---|
| `__init__.py` | Public exports only |
| `fetch/` | Safe fetch: URL rules, public-address guard, pinned HTTP client, bot-wall detection |
| `fetch/urls.py` | `normalise_url`, `registrable_domain`, site label, `public_suffix` (1.1) |
| `fetch/netguard.py` | Range tables, `is_public_ip`, `HostResolver`, `SystemResolver`, `resolve_and_validate` |
| `fetch/throttle.py` | `SiteGate`: limiter and breaker bookkeeping shared by fetcher and renderer |
| `fetch/decode.py` | Content-type gate, HTML sniffing, charset decoding |
| `fetch/fetcher.py` | `HttpSafeFetcher`: pinning, redirect loop, streaming, result mapping |
| `fetch/botwall.py` | Marker table, `detect_bot_wall`, `detect_csr` |
| `render/` | Page rendering in headless Chrome with the fetcher's safety rules |
| `render/renderer.py` | `PlaywrightPageRenderer` |
| `crawl/` | Crawl policy and the site crawler: seeds, links, robots.txt, budgets, guard, assembly |
| `crawl/analysis.py` | `PageAnalyzer` protocol and `SiteContext`: the seam between the crawler and the extractors, ranking and tech rules |
| `crawl/crawler.py` | `DefaultSiteCrawler`: seeds, queue, budgets, sticky state, early exit |
| `crawl/links.py`, `crawl/probes.py` | Link extraction, keyword buckets, scoring, skip rules, blind probes |
| `crawl/dedup.py` | URL `dedup_key` |
| `crawl/mismatch.py` | Wrong-website guard |
| `crawl/robots.py` | robots.txt parsing and matching (4.10), pure |
| `crawl/classify.py` | `DefaultWebsiteClassifier` (11.4) |
| `crawl/assemble.py` | `WebsiteProfile` construction, `fetch_status` precedence |
| `extract/` | Pure, deterministic extractors for emails, phones and social profiles |
| `extract/types.py` | `Evidence` and the candidate types |
| `extract/dom.py` | `parse_page`: HTML into a `ParsedPage` (`page.py`): flattenings, regions, anchors, meta, JSON-LD (only file importing `selectolax`) |
| `extract/emails.py`, `extract/email_filters.py` | Email sources; repairs, validation, junk filters, flags |
| `extract/phones.py`, `extract/phone_text.py` | Phone sources, pre-filters, acceptance |
| `extract/socials.py`, `extract/social_url.py`, `extract/social_rules.py` | Social sources and unwrap; the per-platform rule table |
| `extract/suffix.py` | Public-suffix helpers over the snapshot bundled with `tldextract`: host split, public-suffix test, ccTLD region |
| `rank/` | Contact ranking: aggregation, ordering, caps and `is_official` (`rank.py`); raw score and confidence (`scoring.py`); site context and similarity (`similarity.py`) |
| `verify/` | Phone normalization, mail-domain verification and mail-check folding |
| `verify/phone.py` | `LibPhoneNormalizer` |
| `verify/mx.py`, `verify/mx_lookup.py` | `DnsDomainVerifier`, `MxResolver` |
| `verify/mail_checks.py` | `DefaultMailCheckApplier`, `apply_mail_checks` |
| `tech/` | Rule tables (`rules.py`) and `detect_tech` (`detect.py`): CMS, pixels, mobile friendliness, HTTPS |
| `crawl/data/*.txt`, `extract/data/*.txt` | Starter lists named in sections 4 to 7, loaded once at import (`crawl/lists.py`, `extract/lists.py`) |
| `README.md` | Short module guide |

Exports of `leadatlas.enrich`: `HttpSafeFetcher`, `PlaywrightPageRenderer`, `DefaultSiteCrawler`, `DnsDomainVerifier`, `LibPhoneNormalizer`, `DefaultMailCheckApplier`, `DefaultWebsiteClassifier`, `extract_emails`, `extract_phones`, `extract_socials`, `detect_tech`, `apply_mail_checks`, `registrable_domain`. Everything else is internal. `enrich` imports only `domain` and third-party libraries.

## 13. Fixtures (`backend/tests/fixtures/sites/`)

Small hand-written synthetic HTML (a few KB each, invented businesses; the domains in them are never contacted). Tests never open a socket: HTTP goes through `httpx.MockTransport`, DNS through fake resolvers, rendering through a fake `PageRenderer` that returns the `*.rendered.html` twin.

| Fixture | Exercises |
|---|---|
| `plain/home.html`, `plain/contact.html` | Baseline: footer mailto, `tel:`, socials, nav and footer links |
| `cf_email/home.html` | `data-cfemail` attribute and protection-link fragment |
| `obfuscated/home.html` | Bracketed at/dot in several languages, fullwidth signs, labelled bare "at/dot", a sentence that must not match |
| `split_inline/home.html` | Address split across spans, comment-split, hidden decoy span, glued label and glued phone digits |
| `junk_emails/home.html` | One address per filter F1 to F6, plus `info@myexample.com` that must survive |
| `jsonld_org/home.html` | `@graph` Organization with email, telephone, `sameAs`; a `Person` node that must be skipped |
| `email_classes/contact.html` | Role, free-mail, disposable, own-domain, compliance inbox, `mail@` and `email@` kept |
| `credit_footer/home.html` | Designer credit with email, phone and social |
| `phones_de/impressum.html` | Dates, USt-IdNr, HRB, IBAN, PLZ, Fax, one real national-format number |
| `phones_bd/home.html` | Bengali digits, `+880` form, national `01...` form, a price in Taka, a trade licence number |
| `phones_dotcom/home.html` | `.com` site with national-format numbers only (region comes from hints) |
| `phone_list/branches.html` | 30 numbers in a table (list-page cap) |
| `socials_all/home.html` | One valid profile link per platform, in the footer |
| `socials_reject/home.html` | Share, intent, login, hashtag, post and short links for every platform; a wrapped redirector link; vendor handles |
| `socials_embedded/home.html` | Links inside inline JSON with escaped slashes, `twitter:site` meta, `rel="me"` |
| `csr_shell/home.html` + `home.rendered.html` | App shell under 5 KB |
| `csr_noscript/home.html`, `csr_empty/home.html` | The other two CSR reasons |
| `wall_cloudflare.html`, `wall_perimeterx.html`, `wall_incapsula.html`, `wall_akamai.html`, `wall_datadome.html` | One wall per vendor |
| `not_wall_turnstile_form.html` | Large normal page with a Turnstile widget (must not be a wall) |
| `links_multilang/home.html` | Keywords in all listed languages, native Bengali labels, every skip rule, `contactless-payment` trap |
| `soft_redirect/meta_refresh.html`, `soft_redirect/frameset.html` | Soft redirects |
| `mismatch_parked/home.html` | Parked-domain page (guard fires) |
| `mismatch_bengali/home.html` | Bengali-script site for a Latin-named listing (guard must not fire) |
| `tech/wordpress.html`, `shopify.html`, `wix.html`, `squarespace.html`, `webflow.html`, `joomla.html`, `pixels_all.html`, `plain.html` | One per CMS, all six pixels, and a page with none |
| `charset/cp1252.bin`, `charset/utf8_with_latin1_header.bin` | Decoding order |

## 14. Test plan

Unit tests live in `backend/tests/unit/enrich/`. Parametrised tests are listed once.

| Test | Proves |
|---|---|
| `test_normalise_url_rules` | Each rule of 1.1: scheme, userinfo, single label, decimal and hex IP forms, blocked suffixes, port list, length |
| `test_blocked_ipv4_ranges` (one case per table row, first and last address) | Every IPv4 range is rejected; neighbours just outside are allowed |
| `test_blocked_ipv6_ranges` (each named range) | `::1`, `::`, mapped, NAT64, ULA, link-local, site-local, multicast, Teredo, 6to4, both documentation ranges rejected; `2606:4700::1` allowed |
| `test_mixed_public_and_private_answers_rejected` | One private address among public ones rejects the host |
| `test_pinned_request_shape` | URL host is the validated IP; `Host` header and `sni_hostname` are the real host; keep-alive is off |
| `test_dns_rebinding_resolver_called_once_per_hop` | Fake resolver answers public then `127.0.0.1`; one lookup per hop; the connection uses the first answer |
| `test_redirect_to_private_ip_is_unsafe` | A 302 to `http://10.0.0.5/`, to `localhost`, and to a name resolving to `169.254.169.254` each give `UNSAFE_TARGET` |
| `test_redirect_rules` | Re-validation per hop, cap of 5, HTTPS downgrade refused, loop, missing `Location`, cookie replay only to the same host |
| `test_proxy_gets_ip_literal`, `test_proxy_tunnel_tls_uses_hostname` | The proxy never resolves names; TLS through a tunnel is verified against the hostname |
| `test_byte_cap_streaming` | Stream closed at `max_bytes`; `TOO_LARGE` with a prefix cut at the last `>`; compressed bomb counted expanded |
| `test_content_type_gate` | PDF and image give `NON_HTML` without reading the body; missing header uses sniffing |
| `test_decode_order` | BOM, strict UTF-8 over a wrong header, header, meta, fallback |
| `test_failure_mapping` (one case per row of 1.7) | Status, error prefix and exactly one breaker record per hop |
| `test_limiter_wait_not_charged_to_timeout` | A slow limiter does not cause `TIMEOUT` |
| `test_bot_wall_per_vendor`, `test_small_page_guard`, `test_403_429_503_rules` | Each vendor fixture is a wall; the Turnstile-form page is not; status rules of 2.1 |
| `test_csr_reasons` | Each row of 2.2, and a normal page gives `None` |
| `test_renderer_blocks_resources`, `test_renderer_returns_blocked_without_input`, `test_renderer_non_public_server_addr` | Routing rules; a wall returns `BLOCKED` and no input API is ever called (fake page records calls); post-hoc address check |
| `test_dedup_key`, `test_link_scoring`, `test_whole_token_matching`, `test_skip_rules` | 4.4 to 4.6, including every language and the substring trap |
| `test_seed_probing_order_and_stops` | Variant order, the per-failure table, the listed-path fallback |
| `test_crawl_limits_per_mode`, `test_consecutive_failures_stop`, `test_wall_clock_budget` | 4.1 and the stop table, with a fake clock |
| `test_early_exit_requires_all_three_kinds`, `test_early_exit_waits_for_mandatory_set` | 4.9: an early email alone does not stop the crawl |
| `test_sticky_blocked_and_csr`, `test_render_cap_and_budget` | 2.3 and 4.8 |
| `test_crawl_is_deterministic_under_concurrency` | Shuffled response timing gives an identical profile |
| `test_guard_signals`, `test_guard_fires_on_parked`, `test_guard_unknown_on_script_mismatch`, `test_guard_needs_two_fails` | Section 5, including the Bengali fixture and thin pages |
| `test_email_sources` (one per source) | mailto decoding and query stripping, Cloudflare decoding, JSON-LD, attributes, two-pass text, de-obfuscation |
| `test_email_filter_F1` ... `test_email_filter_F6`, `test_blocked_domain_is_suffix_not_substring` | Each filter drops its example and keeps its counter-example |
| `test_email_repairs`, `test_full_match_guard`, `test_email_scan_is_linear` | R1, R2; "look at example dot com" rejected; a 1.5 MB adversarial input finishes under a fixed time bound |
| `test_email_flags` | `ROLE` (incl. `mail@`, `info2@`, `sales.dhaka@`), `FREE_MAIL`, `DISPOSABLE`, `OWN_DOMAIN` |
| `test_phone_false_positives` | Dates, VAT, HRB, IBAN, prices, coordinates, fax and postcode numbers yield nothing |
| `test_phone_sources_and_acceptance`, `test_phone_region_order`, `test_phone_folding`, `test_phone_list_page_cap` | A1 to A3; hints country before ccTLD; national and E.164 spellings give one contact |
| `test_social_accept_<platform>`, `test_social_reject_<platform>` (11 pairs) | Canonical URL for accepted forms; every reserved segment, content link and short link rejected |
| `test_social_unwrap_and_vendor_handles`, `test_no_personal_linkedin` | Redirector unwrap; vendor exclusion and its own-site exception; `/in/` rejected |
| `test_rank_golden_cases` (the nine rows of section 7) | Exact `R` and confidence |
| `test_official_needs_threshold`, `test_rank_tie_breaking`, `test_caps` | No official contact below 0.6; deterministic order; caps on contacts and sources |
| `test_phone_normalizer_types`, `test_phone_normalizer_edge_cases` | Line-type table; `00` prefix, extension, invalid-but-possible, non-geographic |
| `test_mx_outcomes` (one per row of section 9) | Each DNS result maps to the stated outcome; timeout gives `succeeded=False` |
| `test_mx_host_patterns`, `test_mx_cache_ttl`, `test_mx_inflight_dedup`, `test_no_smtp_ever` | Host classification; failures expire after 300 s; one query for concurrent calls; no socket API besides the resolver is touched |
| `test_tech_cms_and_pixels`, `test_tech_gtm_alone_is_no_pixel`, `test_mobile_and_https` | Section 10 |
| `test_fetch_status_precedence`, `test_profile_fields`, `test_apply_mail_checks` | 11.1 to 11.3, including idempotence and "failed check adds no flag" |
| `test_robots_rules` | Group selection, longest match, `Allow` tie, wildcards, 404 allows all, 5xx disallows the origin, disallowed links never fetched, setting off sends no robots request |
| `test_website_classifier` | `None`, invalid, social host, directory host, own site |
| `test_enrich_imports_only_domain` | Import-linter contract |

## 15. Acceptance criteria

- [ ] All ports of 01 section 4.4 are implemented with the exact signatures; `mypy --strict` and `ruff` are clean; no `Any` without a stated reason.
- [ ] Unit coverage of `enrich/` is at least 85%; `netguard.py`, `urls.py`, `rank.py` and `extract/email_filters.py` are at least 95%.
- [ ] The whole test suite runs with networking disabled.
- [ ] Every row of the range tables in 1.2 has a passing test; a redirect or a second DNS answer cannot reach a non-public address.
- [ ] No code path clicks, types into, or waits out a challenge; walls return `BLOCKED` from both fetcher and renderer.
- [ ] No port method raises for a remote condition; every failure has a `FetchStatus` and a prefixed `error`.
- [ ] Role addresses are present in output with `ROLE`; none of the F1 to F6 examples appear.
- [ ] `is_official` is false for every contact below `official_confidence_threshold`; the nine golden cases match exactly.
- [ ] A DNS timeout yields `succeeded=False` and adds neither `MX_OK` nor `MX_FAIL`.
- [ ] Two crawls of the same fixtures give byte-identical profiles apart from `crawled_at`.
- [ ] No GPL or AGPL dependency in the lockfile; no third-party fingerprint data in the repository.
- [ ] No file in `enrich/` exceeds about 300 lines; `enrich` imports only `domain` and third-party libraries.
- [ ] On the fixture set, at least 95% of emitted emails are syntactically valid and, in the MX-faked integration test, carry `MX_OK` (the PLAN's quality target).

## 16. Pitfalls to design against

| Pitfall seen in the research notes | Our guard |
|---|---|
| DNS rebinding between check and connect | Resolve once per hop, connect to the validated literal IP (1.3); renderer verifies `server_addr` |
| Redirect restriction missing | Manual redirects, full re-validation per hop, cap 5, no downgrade (1.5) |
| Pooled connection reused for another virtual host on the same IP | Keep-alive disabled (1.3) |
| Environment proxy variables silently rerouting requests | `trust_env=False` |
| Substring blacklist dropping legitimate domains | Suffix match on label boundaries (F5), with a counter-example test |
| Role addresses such as `mail@` thrown away as placeholders | Placeholder list is exact-match and excludes role words; `ROLE` flag |
| Asset names and tracker ids read as emails (`x@2x.png`, Sentry ids) | F1 to F3 plus the public-suffix check |
| Quadratic regexes on oversized input | Text cap, token cap, bounded non-nested quantifiers, timing test |
| Inline flattening gluing neighbours onto an address | Two-pass scan and repairs R1, R2 (6.1) |
| "Official" forced onto the first hit | Confidence model with a threshold; no official contact when evidence is weak |
| Region guessing fails on `.com` sites | `ListingHints.country_code` first, ccTLD second (6.2) |
| Dates, VAT and registry numbers read as phones | Pre-filters and label rules (6.2) |
| First match wins, share links accepted as profiles | Per-platform parser with reserved segments and content-link rejection (6.3) |
| Site-builder's own social accounts reported | Vendor handle list with own-site exception |
| Stopping at the first page with an email starves phones and socials | Three-kind early exit after a mandatory set (4.9) |
| Guessed paths 404 on most sites | Link scoring first; at most 2 blind probes, only when no key link exists |
| Wrong website on the listing | Guard with three signals and script awareness (section 5) |
| Rate-limit or DNS failure read as "does not exist" | `CheckOutcome.succeeded=False`; failures cached 300 s only |
| DNS cache that never expires | TTL on every cache entry |
| GPL fingerprint engine; catastrophic backtracking in it | Own substring rule table on capped input (section 10) |
| Empty HTML counted as a site failure | Recorded as success; handled as a render candidate (1.6, 2.2) |
| Failure counted twice, breaker opening early | Exactly one breaker record per hop (1.8) |
| One bad page or site killing the batch | Failures are data; a sub-page failure never fails the crawl |
| Completion-order results making runs differ | Results processed in queue order (4.7) |
| Proxy not covering the HTTP client, or leaking the real IP on fallback | One switch for fetcher and renderer; never fall back to direct |
| Personal data collected by accident | `Person` JSON-LD nodes and personal profile URLs skipped; platforms never fetched |

## 17. Contract change requests and settings

**Resolved — see [_reviews/decisions-phase1.md](_reviews/decisions-phase1.md).** CCR-1 accepted (`FetchResult.headers`). CCR-2 accepted as the port `MailCheckApplier`; the storage-side `apply_mail_check` was rejected, so the orchestrator applies and then saves once. CCR-3 merged into the port `WebsiteClassifier` (`classify`, `registrable_domain`; section 11.4). CCR-4 accepted with modifications: freshness is applied by `WebsiteRepo.get_fresh` with one TTL name `website_failure_ttl_s` (conclusive: `HTTP`, `RENDERED`, `TOO_LARGE`, `NON_HTML`, `UNSAFE_TARGET`), and a cached profile with `mismatch=True` is never reused (always re-crawled with the current listing's hints). CCR-5 accepted (`ContactFlag.LISTING_MATCH`: set on a phone or WhatsApp contact whose E.164 equals `hints.phone_e164`). robots.txt: respected by default (4.10). `WebsiteProfile.enrich_mode` records the crawl depth (06 CR-15d). Remaining notes: `PhoneNumber.country_code` cannot express non-geographic numbers; a positive cached profile is reused without re-running the guard.

Settings (prefix `LEADATLAS_`, in 01 §7.4):

| Setting | Default | Reason |
|---|---|---|
| `site_user_agent` | `Mozilla/5.0 (compatible; LeadAtlas/<version>)` | Honest product identifier for website fetches; its product token is used for robots.txt |
| `site_fetch_use_proxy` | `false` | Website fetches go direct by default |
| `fetch_allowed_ports` | `80,443,8080,8443` | Limits the SSRF surface |
| `dns_timeout_s` | `5.0` | Host resolution and MX lookups |
| `dns_concurrency` | `8` | Parallel MX lookups |
| `mx_cache_ttl_s` / `mx_failure_cache_ttl_s` | `86400` / `300` | Failures must expire quickly |
| `crawl_site_parallel` | `2` | Concurrent fetches inside one site (the per-domain limiter still applies) |
| `crawl_max_consecutive_failures` | `3` | Stop a dead site early |
| `crawl_blind_probes` | `2` | Guessed paths when no key link exists; `0` disables |
| `crawl_respect_robots` | `true` | Section 4.10 |
| `render_min_budget_s` | `5` | Do not start a render that cannot finish |
| `render_networkidle_s` / `render_settle_s` | `2` / `8` | Renderer wait caps |
| `contacts_max_per_kind` / `socials_max_per_platform` | `10` / `3` | Output caps |
| `website_failure_ttl_s` | `86400` | Freshness of a non-conclusive profile (shared with 05 and 06) |
