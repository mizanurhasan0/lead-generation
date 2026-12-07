# leadatlas.maps

Purpose: Google Maps collection: path table, parser, fast / browser / hybrid collectors, detail
enricher, consent handling, block signals. Spec: `docs/spec/02-maps.md`. Verified facts about
Google: `spikes/findings.md`, ADR-0001 (fast endpoint), ADR-0003 (headed Chrome), ADR-0004
(scroll data from network responses). Imports only `leadatlas.domain` (import-linter contract).

Hard rules kept here: no challenge solving (a block is returned as `CollectResult.block`); no
user-agent editing, no stealth, no init scripts; Chrome is only ever launched headed; unknown is
`None`; `FormatChanged` is the only remote exception (raised by the parser); no direct sleep,
clock or randomness (`Clock`, `Rng`, `RateLimiter` are injected).

## Public API (`leadatlas.maps`)

| Name | What it does |
|---|---|
| `GooglePlaceParser(clock, table=PATH_TABLE, limits=None)` | `PlaceParser`: search and place payloads to `ParseResult` |
| `PATH_TABLE`, `ParserLimits` | Declarative field table; parser size guards |
| `MapsTuning.from_settings(settings)` | Every `maps_*` tunable plus `fast_page_size`, `fast_max_pages`, Google pacing values |
| `maps_google_origin` | The setting every Maps URL is built from (default `https://www.google.com`, the `GOOGLE_ORIGIN` constant). The collectors, the detail enricher, the in-page transport, the response capture and the place links all follow it, so the offline tests can point the module at a fake server |
| `MapsDeps(parser, clock, rng, rate_limiter, proxy_pool, tuning)` | Collaborators shared by all collectors |
| `FastCollector(deps, transport)` | `CollectMode.FAST`: paged `/search?tbm=map` requests (pb `7i`/`8i`), stop rules, saturation, empty guard |
| `build_fast_transport(tuning, browsers, clock)` | `httpx` / `in_page` / `auto` per `maps_fast_transport`; UA from `maps_fast_user_agent` or read once from the installed Chrome |
| `BrowserManager(tuning, clock, PlaywrightLauncher())` | Lazy headed Chrome, context pool and retirement, page lifecycle, recycle; `BrowserLifecycle.close_contexts`, `abort_active`, `aclose` |
| `BrowserCollector(deps, browsers)` | `CollectMode.DETAILED`: direct navigation, consent, feed wait, state blob, scroll with network capture (branch N) or place-page harvest (branch D) |
| `HybridCollector(fast, browser, rate_limiter=, clock=, tuning=)` | `CollectMode.HYBRID`: fast first; browser only after transport-level refusals; fast switch |
| `GoogleDetailEnricher(deps, transport, browsers)` | `DetailEnricher`: place-page strategy Q; preview strategy P behind the setting `maps_detail_preview_enabled` (UNVERIFIED, off by default) |

Bootstrap sketch:

```python
tuning = MapsTuning.from_settings(settings)
deps = MapsDeps(
    GooglePlaceParser(clock, limits=ParserLimits(max_payload_chars=tuning.max_payload_chars)),
    clock,
    rng,
    limiter,
    proxies,
    tuning,
)
browsers = BrowserManager(tuning, clock, PlaywrightLauncher())
fast = FastCollector(deps, build_fast_transport(tuning, browsers, clock))
browser = BrowserCollector(deps, browsers)
collectors = {
    FAST: fast,
    DETAILED: browser,
    HYBRID: HybridCollector(fast, browser, rate_limiter=limiter, clock=clock, tuning=tuning),
}
# on shutdown: await browsers.aclose(); on job cancel: await browsers.close_contexts()
```

## Accepted deviations from 02-maps.md

Decisions of the T2.1 review (`docs/spec/_reviews/decisions-phase1.md`, W2-4). Each is covered
by tests under `backend/tests/unit/maps/`.

- **Limited view (02 §9, decision a).** A limited view is a warning only (`limited_view`,
  `limited_view_suspected`). Nothing is relaunched and no context of another search is closed;
  the places gathered are returned as they are.
- **Consent outside the reject table (02 §7 step 1, decision b).** A consent page whose language
  is not in the 12-language table stays a `CONSENT_WALL` block. Step 1's fallback ("click the
  first button of the first form") is deliberately not implemented: no button is guessed and
  "accept" is never pressed. The click itself re-reads the control's label in the page and clicks
  only while it is still the label that was judged a reject label.
- **Block markers on Maps documents (02 §8, decision c).** A Maps document's body lists
  businesses, so the text markers ("unusual traffic", the reCAPTCHA markup) are applied to its
  `<title>` only; the `/sorry/` URL, the document status and the consent form are checked on
  every document. A business called "Unusual Traffic Bar & Grill" in a feed is never a block.
- **Empty guard after a failed control (02 §8.4, decision d).** Once a control search failed the
  anomaly is latched: every later empty cell runs a control search and stays an `EMPTY_ANOMALY`
  block (`control_failed`) until one passes.
- **Collect budget (02 §4.3).** The budget ending has its own stop cause (`collect_budget`): the
  result carries `incomplete:collect_budget`, is never saturated, and the budget bounds every
  stage of a search (navigation, consent, feed wait, state read, scroll, place pages), not only
  the scroll. A wait that ends because the budget is over is "incomplete", never a block.
- **Capture (02 §4.4 N).** Before finishing, a search waits for matching requests still in flight,
  not only for bodies being read. The page's own first result response (its preload, the same
  records as the state blob) is not counted as a second page in `pages_fetched`.

## Files

| File | Responsibility |
|---|---|
| `paths.py`, `parser*.py`, `pb.py` | Path table, parser, fast-search `pb` (task T1.1) |
| `tuning.py` | `MapsTuning` and the spec's fixed numbers as named constants |
| `deps.py` | `MapsDeps` |
| `urls.py` | Hosts, search and place URLs, `hl` pinning, `parse_place_href`, Maps-document test |
| `transport.py` | `GoogleTransport`, `TransportResponse`, `HttpxTransport` (no cookies, Chrome UA, 2 same-site hops); every `httpx.RequestError` becomes a `TransportError` |
| `transport_page.py` | `InPageTransport`, `AutoTransport`, `build_fast_transport`; a consent wall on its page is a `CONSENT_WALL` block, a slow answer a timeout |
| `retry.py` | One request with the 2 s / 4 s retry rule, block instead of raise; `TransportRefusedError` is not retried |
| `signals.py` | `classify_http`, `classify_page`, `title_text`, `empty_shape`, `make_signal` |
| `empty_guard.py` | Clean-empty streak, control search, latch after a failed control (02 §8.4) |
| `saturation.py` | `StopCause` (with `collect_budget`), `is_saturated` (D:S1) |
| `limited_view.py` | Limited-view detector (02 §9) |
| `gathered.py` | Merge by dedup key, warnings, the preload rule, final `CollectResult` |
| `fast.py` | `FastCollector` |
| `browser.py` | `MapsPage` and other browser Protocols, `ContextOptions` (no UA field) |
| `browser_playwright.py` | Playwright adapters, headed launch, resource blocking |
| `browser_manager.py` | `BrowserManager`, `BrowserSession` (the transport's permanent session does not count as a running search) |
| `control_search.py` | The browser's control search of 02 §8.4; cut short by the budget it gives no verdict |
| `navigation.py` | `goto_with_retry`: one retry, capped to the collect budget; timeout and connection failures give different blocks |
| `page_scripts.py` | In-page JS: state reader, feed metrics/scroll, link harvest, consent probe/click, in-page fetch and its abort |
| `page_reader.py` | Page block check, `StateReader`, feed wait; every wait is measured on the injected `Clock` |
| `consent.py` | `ConsentHandler` and the 12-language reject table |
| `scroll.py` / `scroll_driver.py` | Scroll state machine (pure) / the loop with capture draining |
| `capture.py` | Branch N request and response capture |
| `harvest.py` | Branch D place-page reads (`HarvestPlan`, `HarvestStop`) |
| `browser_collector.py` | `BrowserCollector` |
| `hybrid.py` | `HybridCollector`, `FastSwitch` |
| `detail.py`, `detail_rules.py`, `kill_switch.py`, `preview.py` | Detail enricher, identity and merge rules, P kill switch, UNVERIFIED preview `pb` |

## Tests

- `make test` (from the repository root): `backend/tests/unit/maps/` (scripted transport and a
  scripted `MapsPage`, `FakeClock`/`FakeRng`/`FakeRateLimiter`) and
  `backend/tests/integration/google/test_fast_fake_server.py` (real `httpx` against the local
  fake server `backend/tests/fakes/google_server.py`, stdlib asyncio, bound to 127.0.0.1).
- `make test-browser`: `backend/tests/integration/google/test_browser_chrome.py` drives the
  installed Chrome headed off-screen; every request is fulfilled by Playwright routing from
  fixture payloads. No test opens a real Google URL.
- Synthetic pages copy real fixture records in memory with fresh ids; fixtures are never edited.
