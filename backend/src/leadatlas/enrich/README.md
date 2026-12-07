# leadatlas.enrich

Purpose: website enrichment. Spec: `docs/spec/04-enrich.md`. Imports only `leadatlas.domain` and
third-party libraries (httpx, idna, tldextract, charset-normalizer, playwright).

## Layout (T1.3 part)

| Package | Contents |
|---|---|
| `fetch/` | `body` (own gzip/deflate inflation bounded by the byte cap; stacked or unknown codings refused), `call` (per-call state, pinned request, redirect rules), `urls` (1.1 URL rules, `registrable_domain` over tldextract's bundled snapshot, no network), `netguard` (1.2 address tables, `HostResolver`, `SystemResolver`), `fetcher` (`HttpSafeFetcher`: IP pinning with Host + SNI, manual redirects re-validated per hop, per-call cookie jar, caps), `response`/`decode` (1.6 body handling), `outcome` (1.7 mapping), `throttle` (`SiteGate`: one breaker record per hop), `botwall` (2.1 walls, 2.2 CSR), `htmlinfo` (bounded stdlib page scan used by the crawl policy) |
| `render/` | `PlaywrightPageRenderer` (headless Chrome, fresh context per call, no input of any kind), `egress` (per-render loopback proxy: every Chrome connection, including redirects Chrome follows itself, is validated with the fetcher's rules and pinned to a validated IP; WebSockets are blocked), `hosts` (per-render host table shared by routing and egress), `routing` (first-layer request filter), post-hoc `server_addr` check (second layer), `browser` (the Protocol slice of Playwright it uses), `launcher` (global proxy `per-context`, so a context without the egress fails closed) |
| `crawl/` | `DefaultSiteCrawler`, seeds and soft redirects, link scoring and skip rules, dedup key, queue, robots.txt (RFC 9309), wrong-website guard, budgets and sticky state, `WebsiteProfile` assembly, `DefaultWebsiteClassifier`; starter lists in `crawl/data/`; `analysis.py` (the `PageAnalyzer` seam below) |
| `extract/`, `rank/`, `tech/` | T1.4: extractors, ranking, tech detection. `extract/suffix.py` keeps the suffix queries the email and social rules need and re-exports `registrable_domain` from `fetch/urls.py`: one implementation (W1-12), with the 253-character host cap |
| `verify/` | T1.4: `LibPhoneNormalizer`, `DnsDomainVerifier`, and the one mail-check implementation `apply_mail_checks` / `DefaultMailCheckApplier` (`verify/mail_checks.py`, W1-14) |

## Seam to the extractors (T1.4): `crawl/analysis.py`

`DefaultSiteCrawler(settings, fetcher, renderer, phones, clock, *, analyzer, robots_fetcher=None)`
receives a `PageAnalyzer`:

| Method | Wraps (04) |
|---|---|
| `extract(doc: PageDoc, *, regions) -> PageFindings` | `dom.parse_page` + `extract_*_from_parsed` (section 6); findings are opaque to the crawler |
| `contact_keys(findings) -> frozenset[str]` | distinct contact values of a page (DEEP "no new value" exit) |
| `rank(findings_seq, *, site: SiteContext, threshold) -> tuple[Contact, ...]` | `rank_contacts` (section 7); also used for the early exit (4.9) |
| `detect_tech(docs, *, homepage_final_url, headers) -> TechProfile` | `detect_tech` (section 10) |
| `social_contact(url) -> Contact \| None` | the 6.3 platform parser, for a homepage that redirects to a social profile (4.2) |

The production adapter is `jobs.ExtractorPageAnalyzer` (over T1.4's functions), built in
`leadatlas.bootstrap`; `SiteContext` here has the same fields as 04 section 7's. `robots_fetcher` defaults to the fetcher when it has
`fetch_text` (`HttpSafeFetcher` does); with `crawl_respect_robots=true` and none available the
constructor raises `ConfigError`.

## Public API

The thirteen names of 04 section 12: `HttpSafeFetcher`, `PlaywrightPageRenderer`,
`DefaultSiteCrawler`, `DnsDomainVerifier`, `LibPhoneNormalizer`, `DefaultMailCheckApplier`,
`DefaultWebsiteClassifier`, `extract_emails`, `extract_phones`, `extract_socials`, `detect_tech`,
`apply_mail_checks`, `registrable_domain` (`tests/unit/enrich/test_exports.py` checks them). Plus
the analyzer seam: `PageAnalyzer`, `PageFindings`, `SiteContext`.

Two settings change where requests and lookups go (both `None` by default, then nothing changes):

- `site_fetch_gateway` (`host:port`, or `[ipv6]:port`): every website request, robots.txt
  included, is sent to that gateway instead of the URL's own host and port; the path and the
  `Host` header stay. No name is resolved and the public-address rule does not run (the gateway
  operator's), the URL rules (ports, userinfo, blocked names) still run first, and the renderer
  fails closed with an `ERROR` result, so Chrome is never sent to the real site. It exists for
  the offline tests and for an operator who routes all website traffic through one egress
  gateway (`fetch/netguard.py: resolve_gateway`, `fetch/call.py: build_request`).
- `dns_server` (`host`, or `host:port`, port 53 unless given): every DNS lookup of the mail
  verifier and of the doctor's probes goes to that server (`Resolver(configure=False)`), never
  to the system resolver configuration (`verify/mx_lookup.py`).

`domain/settings/hosts.py: parse_host_port` is the one rule that validates both when settings
are built: no scheme, path, query, fragment, whitespace, `@` or credentials, port 1 to 65535.

## Tests

`make test` (unit tests in `backend/tests/unit/enrich/`, fixtures in `tests/fixtures/sites/`;
HTTP via `httpx.MockTransport`, DNS via fake resolvers, no sockets). `make test-browser` runs the
real-Chrome renderer tests, every request fulfilled from fixtures.
