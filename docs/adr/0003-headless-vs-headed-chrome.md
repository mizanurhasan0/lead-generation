# ADR-0003: Headed vs headless Chrome for Maps collection

Status: proposed (draft from Phase 0 spike S3, 2026-11-27). Evidence: `spikes/findings.md` §S3.

## Context

The browser collector drives the installed Chrome via Playwright (`channel="chrome"`). Research notes reported a "limited view" for
headless user agents. The spec forbids UA or fingerprint spoofing.

## Findings

| mode | navigator.userAgent | review_count (first 20) | hours | thumbnails |
|---|---|---|---|---|
| headed | `... Chrome/158.0.0.0 Safari/537.36` | 20/20 | 7 days | 20/20 |
| headless (`headless=True`, new headless) | `... HeadlessChrome/158.0.0.0 Safari/537.36` | 0/20 | today only | 0/20 |
| headed, window at `-2400,-2400` | `... Chrome/158.0.0.0 Safari/537.36` | 20/20 | 7 days | 20/20 |

OBSERVED: rating, phone, website and categories were the same in all three modes. OBSERVED: plain httpx with UA `python-httpx` gets the same
limited view, and httpx with a normal Chrome UA string gets full data. INFERRED: the trigger is the UA string.

## Decision (proposed)

Run the browser collector **headed only**: an off-screen window (`--window-position=-2400,-2400`) on desktops, and a virtual display (Xvfb) in
Docker or on a server. Never `headless=True`, and never rewrite the UA (spec rule). At startup and on the canary, assert that
`navigator.userAgent` does not contain `HeadlessChrome` and that review counts are present. If either check fails, stop with a
distinct `stop_reason` (`limited_view`) instead of silently storing incomplete data.

## Consequences

- The container image needs Xvfb (or similar) and a real Chrome install. Memory use is a bit higher than headless.
- Merge rule matters: a limited-view record must not overwrite an existing review_count (spec rule 6 already covers null-overwrite).
- The fast path (ADR-0001) reduces how often the browser runs at all.

## Alternatives

- **Headless + UA string replaced** (`HeadlessChrome` → `Chrome`): would likely restore data, but it is UA spoofing and is forbidden by spec.
- **Headless, accept missing review_count/hours/photos:** loses fields that lead scoring uses. Rejected.
- **Old headless mode (`--headless=old` / chrome-headless-shell):** not tested. It still presents a HeadlessChrome UA, so the same limited view is likely (INFERRED).
