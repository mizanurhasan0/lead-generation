# LeadAtlas engineering spec: overview

Status: draft for implementation. Language: English (the product plan for the owner is [../PLAN.md](../PLAN.md), in Bangla).

This folder is the single source of truth for implementation. If code and spec disagree, fix one of them in the same change; never leave them apart.

## How to read this spec

| File | Scope | Phase |
|---|---|---|
| [01-contracts.md](01-contracts.md) | Domain models, enums, ports (interfaces), pipeline, defaults, API surface. **Every module codes against this.** | 0 |
| [02-maps.md](02-maps.md) | Google Maps collection: path table, parser, fast and browser collectors, detail enricher, consent, block signals | 1 |
| [03-coverage-scoring.md](03-coverage-scoring.md) | Geocoding, adaptive grid, clipping, distance; lead scoring | 1 |
| [04-enrich.md](04-enrich.md) | Safe fetch, crawl policy, render escalation, extractors, ranking, verification, tech detection | 1 |
| [05-storage.md](05-storage.md) | PostgreSQL schema, repositories, dedup and merge policy, migrations | 1 |
| [06-jobs-reliability.md](06-jobs-reliability.md) | Orchestrator, task queue, checkpoints and resume, rate limiting, circuit breaker, proxy pool, canary | 1 |
| [07-export-cli.md](07-export-cli.md) | Export generator (CSV, XLSX, JSON, webhook) and the Typer CLI | 1 |
| [08-api.md](08-api.md) | FastAPI routers, auth, SSE progress, error format | 2 |
| [09-frontend.md](09-frontend.md) | Next.js dashboard: pages, components, data fetching, tests | 2 |
| [10-outreach.md](10-outreach.md) | SMTP, templates, campaigns, suppression, compliance rules | 3 |
| [11-quality.md](11-quality.md) | Tooling, Definition of Done, test strategy, fake Google server, CI | 0 |
| [12-tasks.md](12-tasks.md) | Task graph, folder ownership, waves, agent brief template, acceptance criteria | 0 |

Research notes that justify the design are in [../research/](../research/). They describe ideas and facts from reference projects in our own words.

## Non-negotiable rules

1. **Clean room.** No code is copied or ported from any reference project. Implementers read this spec and the research notes only. They do not open reference repositories.
2. **No challenge solving.** The system never solves or clicks through CAPTCHAs, Turnstile, or any bot challenge. On a block it stops that target, cools down, and reports the reason.
3. **Business data only.** No reviewer names or avatars, no owner personal profiles. Review text is not stored in v1.
4. **No silent success.** A job that hit a timeout, a block, or an error budget ends `partial` with a `stop_reason`, never `completed`.
5. **Unknown is `None`.** No sentinel strings such as "N/A". An empty result and a failed check are different values (see `CheckOutcome`).
6. **Never overwrite good data with nothing.** Merges keep an existing non-null value when the new value is null.
7. **Outreach compliance is built in.** A campaign cannot send without an unsubscribe link, suppression check at send time, and rate caps.

## Architecture

```
frontend (Next.js)  ──REST + SSE──►  api (FastAPI, thin)
                                        │
                                   jobs (orchestrator, queue tasks)
            ┌───────────┬──────────────┼──────────────┬───────────┐
          maps      coverage        enrich         scoring    export / outreach
            └───────────┴──────┬───────┴──────────────┴───────────┘
                          reliability (rate limit, breaker, proxy, canary)
                               │
                          storage (PostgreSQL)          domain (pure models, used by all)
```

### Layer and import rules

- `domain` imports nothing from the project and performs no I/O.
- `maps`, `coverage`, `enrich`, `scoring`, `export`, `outreach`, `reliability`, `storage`, `opendata` import `domain` only, plus each other **only through ports defined in `domain.ports`**. They never import each other's concrete classes.
- `jobs` wires ports together. It is the only place that knows the whole pipeline.
- `api` and `cli` call `jobs` and repositories. They contain no business logic.
- Concrete implementations are assembled in one composition root: the `leadatlas/bootstrap/` package.

These rules are enforced by an import-linter contract in CI (see [11-quality.md](11-quality.md)).

## Repository layout and ownership

Each folder has exactly one owning task at a time (see [12-tasks.md](12-tasks.md)). Two agents never edit the same folder in the same wave.

```
leadatlas/
├── backend/
│   ├── pyproject.toml  uv.lock
│   ├── src/leadatlas/
│   │   ├── domain/        models.py enums.py ports.py errors.py settings.py
│   │   ├── maps/
│   │   ├── coverage/
│   │   ├── enrich/
│   │   ├── scoring/
│   │   ├── reliability/
│   │   ├── storage/       (includes migrations/)
│   │   ├── jobs/
│   │   ├── export/
│   │   ├── opendata/      second lead source: Overture Maps places
│   │   ├── outreach/
│   │   ├── api/
│   │   ├── cli/
│   │   └── bootstrap/
│   └── tests/
│       ├── unit/<module>/
│       ├── integration/
│       ├── fixtures/      google/ sites/
│       └── fakes/         in-memory port implementations shared by all tests
├── frontend/
├── webview/               stopgap local lead page until the Phase 2 dashboard exists
├── spikes/                Phase 0 experiments, not shipped
├── docs/                  PLAN.md  spec/  research/  adr/
├── docker-compose.yml  Makefile  .github/workflows/ci.yml
```

## Runtime and tooling decisions

| Item | Decision |
|---|---|
| Python | 3.13 or newer. Local development machine has 3.14. Code must run on both |
| Packaging | `uv`, lockfile committed |
| Web API | FastAPI, Pydantic v2 |
| Browser | Playwright driving the installed Google Chrome (`channel="chrome"`); no user-agent spoofing |
| HTTP | `httpx` async |
| Database | PostgreSQL 16+, SQLAlchemy 2 async, Alembic |
| Queue | Postgres-backed, behind the `TaskQueue` port. Library choice is validated in Phase 0 (ADR-0002) |
| Frontend | Next.js App Router, TypeScript strict, TanStack Query, Tailwind, shadcn/ui, Leaflet |
| Lint, types, tests | ruff, mypy `--strict`, pytest, import-linter; ESLint, Vitest, Playwright |
| Deployment | Docker Compose on the owner's machine; all configuration through environment variables so it can move to a server unchanged |

## Glossary

| Term | Meaning |
|---|---|
| Place | One business record as parsed from Google Maps, before persistence |
| Business | A persisted, deduplicated Place |
| Cell | One rectangular search area of the adaptive grid |
| Saturated cell | A cell whose result count hit the per-search cap, so it must be split |
| Website profile | The cached result of crawling one registrable domain |
| Contact | An email, phone, or social profile attached to a website or business |
| Lead | A Business joined with its website profile, contacts, and score |
| Block signal | Evidence that a target is refusing us (CAPTCHA, 429, unusual-traffic page) |
| Canary | A scheduled known-answer search that detects parser or selector drift |
