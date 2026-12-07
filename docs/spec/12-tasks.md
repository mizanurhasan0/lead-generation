# 12. Tasks, ownership and build waves

This file drives the multi-agent build. The lead (coordinator) assigns tasks, integrates, runs the full gate, and commits. Implementer agents never commit.

## 1. Rules for every task

1. **Read first:** [00-overview.md](00-overview.md), [01-contracts.md](01-contracts.md), [11-quality.md](11-quality.md), the module spec(s) named in the task, and [_reviews/decisions-phase1.md](_reviews/decisions-phase1.md). Do not read `docs/research/` or any third-party code (clean room). Spike facts are in `spikes/findings.md` and `docs/adr/`.
2. **Own only the listed paths.** Never edit files owned by another task, `domain/`, `docs/`, or shared fakes outside your listed fakes. If you need a contract change, stop that part and report a **contract change request** (what, why, exact signature). The lead decides.
3. **Code against ports.** Import other modules only through `leadatlas.domain`. Use fakes from `tests/fakes/` for everything outside your module.
4. **Definition of Done** from 11-quality §1, including `make check` green for the whole repository, not just your folder.
5. **No network in tests** except tests marked `live` (never required for Done). Browser tests are marked `browser` and use Playwright routing from fixtures.
6. **Hand-back report:** files changed; acceptance criteria from the module spec ticked with evidence (test names); the tail of `make check`; contract change requests; deviations from the spec with reasons; known gaps.

## 2. Phase 1 task list

| Id | Task | Spec | Owns (paths under `backend/`) | Depends on |
|---|---|---|---|---|
| T1.1 | Maps path table and parser | 02 §1–2 | `src/leadatlas/maps/paths.py`, `maps/parser*.py`, `maps/pb.py`, `tests/unit/maps/test_paths*.py`, `tests/unit/maps/test_parser*.py` | domain |
| T1.2 | Coverage and scoring | 03 | `src/leadatlas/coverage/**`, `src/leadatlas/scoring/**`, `tests/unit/coverage/**`, `tests/unit/scoring/**` | domain |
| T1.3 | Enrich: safe fetch, renderer, crawl policy, site crawler | 04 §1–5, 11 | `src/leadatlas/enrich/fetch/**`, `enrich/render/**`, `enrich/crawl/**`, `enrich/__init__.py`, `tests/unit/enrich/fetch/**`, `tests/unit/enrich/crawl/**`, `tests/fixtures/sites/**` | domain |
| T1.4 | Enrich: extractors, ranking, phone, mail check, tech | 04 §6–10 | `src/leadatlas/enrich/extract/**`, `enrich/rank/**`, `enrich/verify/**`, `enrich/tech/**`, `tests/unit/enrich/extract/**`, `tests/unit/enrich/verify/**`, `tests/unit/enrich/tech/**` | domain |
| T1.5 | Reliability | 06 Part B | `src/leadatlas/reliability/**`, `tests/unit/reliability/**` | domain |
| T1.6 | Storage | 05 | `src/leadatlas/storage/**` (incl. migrations), `tests/integration/db/**`, `tests/fakes/repos.py`, `tests/contract/repos/**` | domain, PostgreSQL |
| T2.1 | Maps collectors: fast, browser, hybrid, detail, consent, signals | 02 §3–9 | `src/leadatlas/maps/` all files not owned by T1.1, `tests/unit/maps/` other files, `tests/integration/google/**`, `tests/fakes/google_server.py` | T1.1, T1.5 |
| T2.2 | Jobs: orchestrator, queue, worker, bootstrap | 06 Part A | `src/leadatlas/jobs/**`, `src/leadatlas/bootstrap/**`, `tests/integration/pipeline/**`, `tests/unit/jobs/**` | T1.2, T1.5, T1.6 (fakes), port fakes |
| T2.3 | Export and CLI | 07 | `src/leadatlas/export/**`, `src/leadatlas/cli/**`, `tests/unit/export/**`, `tests/unit/cli/**`, `tests/fixtures/export/**` | T1.6 fakes, T2.2 `JobService`/`JobRunner` interfaces |
| T3.1 | Integration and end-to-end check | 11 §4 | `tests/integration/e2e/**`; fixes are routed back to owners | all of the above |

Notes:

- T1.3 and T1.4 share the `enrich/` package but own disjoint sub-packages. `enrich/__init__.py` (public exports) is owned by T1.3; T1.4 reports the names it wants exported and the lead adds them at integration.
- T1.6 needs PostgreSQL. Database tests are marked `db`; when no database is reachable they skip with a clear message locally. T1.6 is not Done until `make test-db` passes against the compose `db` service.
- T2.2 may start against fakes as soon as T1.6 publishes `tests/fakes/repos.py` (the in-memory repositories that pass the shared repository contract tests).
- T2.3 codes the CLI against the `JobService` and `JobRunner` signatures in 06; until T2.2 lands it uses a stub.

## 3. Waves

| Wave | Tasks (in parallel) | Exit condition |
|---|---|---|
| 0 | T0.1 scaffold, T0.2 domain + fakes, spikes S1–S3, contract reconciliation | Done (commits `9ff00e3`, `26eb9ef`, reconciliation) |
| 1 | T1.1, T1.2, T1.3, T1.4, T1.5, T1.6 | Each task reviewed and integrated; `make check` and `make test-db` green |
| 2 | T2.1, T2.2, T2.3 | Same |
| 3 | T3.1 plus one live smoke run by the lead (tiny search, three real sites) | Phase 1 acceptance (section 5) |

Each task in a wave runs as its own agent in an isolated git worktree. After an implementer hands back, a **separate reviewer agent** with a fresh context reviews the diff against the spec and 11-quality §9. Findings go back to the implementer (same agent, resumed). The lead merges only after review findings are resolved, then runs the full gate on `main`.

## 4. Agent brief template

```
You are implementing <task id> <title> for LeadAtlas.
Project: <path>. Worktree branch: <branch>.
Read: 00, 01, 11, 12 §1, <module spec sections>, _reviews/decisions-phase1.md.
Own only: <paths>. Use fakes: <list>.
Deliver: code + tests meeting <spec> acceptance criteria and 11 §1 Definition of Done.
Do not: commit, push, edit other paths, read docs/research or third-party code,
        make network calls in tests, solve or bypass any bot challenge.
Hand back: report per 12 §1.6.
```

## 5. Phase 1 acceptance

1. `leadatlas search "coffee shop" --city "Austin" --country US --yes` (and a Dhaka equivalent) completes or ends `partial` with a stated reason, and writes CSV and XLSX.
2. A city search with grid returns more unique places than a single search's cap, with zero duplicate `place_id`s.
3. Phones are E.164 with a line type; emails carry flags and MX results; every contact has a confidence and sources.
4. Killing the process mid-job and running `leadatlas jobs resume <id>` finishes without duplicates.
5. A scripted block (fake server) ends the job `partial(blocked)` with saved rows kept.
6. `make check` and `make test-db` are green; coverage gates met; every module has a README.
7. Measured on the live smoke run and recorded in `docs/benchmarks.md`: places per minute in fast mode, email found-rate, verified-email rate.
