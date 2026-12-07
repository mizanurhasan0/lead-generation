# leadatlas.scoring

Purpose: explainable 0..100 lead scores under named weight profiles.
Spec: `docs/spec/03-coverage-scoring.md` part B. Pure and synchronous; imports only
`leadatlas.domain` and the standard library.

## Public API (`leadatlas.scoring`)

| Name | Notes |
|---|---|
| `WeightedScorer` | `domain.ports.Scorer`: `score(lead, profile)`, `profile_names()`, `with_custom(profiles)` (validates, returns a new scorer; replaces custom profiles loaded earlier) |
| `BUILTIN_PROFILES` | `default`, `needs_website`, `runs_ads`, `contactable` (read-only mapping) |
| `SIGNAL_NAMES` | the 18 signals in catalogue order (15 positive, 3 penalties) |
| `validate_profile` | raises `InvalidInput` listing every rule a custom profile breaks |

## How a score is computed

Each signal gives a permille value (0..1000) and a reason from `LeadFacts`. Points are
`(w * v + 500) // 1000` (mirrored for penalties), all integer arithmetic; only the rating and
review curves use floats. Positive weights sum to 100, so totals stay within 0..100, and a
`floor` part keeps `sum(parts) == total` when penalties push the raw score below 0. Unknown data
(not crawled, check failed) earns 0, never a penalty. Scores ignore `distance_m`, `in_area` and
`score` on the lead, so they do not depend on the job.

## Files

`facts.py` derived facts · `signals.py` catalogue · `profiles.py` built-ins and validation ·
`scorer.py` the port implementation.

## Tests

`make test` (unit tests in `backend/tests/unit/scoring/`; golden leads in `golden.py`).
