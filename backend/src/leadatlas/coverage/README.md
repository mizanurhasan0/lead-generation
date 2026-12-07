# leadatlas.coverage

Purpose: turn a location into a search area, tile it into an adaptive grid of map cells, split
saturated cells, clip results to the area and estimate the cost of a job.
Spec: `docs/spec/03-coverage-scoring.md` part A. Imports only `leadatlas.domain`, the standard
library, `httpx` and `structlog`.

## Public API (`leadatlas.coverage`)

| Name | Kind | Notes |
|---|---|---|
| `NominatimGeocoder` | `domain.ports.Geocoder` | bbox and radius without network; cities through Nominatim, paced by `RateLimiter("nominatim")`, retried with `Clock.sleep`, cached through `GeocodeCache` |
| `QuadGridPlanner` | `domain.ports.GridPlanner` | `initial_cells`, `split`, `can_split`, `estimate`; pure and deterministic |
| `CoverageSettings` | frozen dataclass | built in `bootstrap.py` with `CoverageSettings.from_settings(settings)` |
| `InMemoryGeocodeCache` | `domain.ports.GeocodeCache` | for tests and the CLI without a database |
| `haversine_m`, `distance_from_center_m`, `is_in_area` | pure functions | injected into `jobs` as callables |
| `make_cell_id`, `EARTH_RADIUS_M` | pure function, constant | cell ids are `sha256("v1|edges in µ°|zoom|depth")[:20]` |

## Files

`geo.py` constants, micro-degrees, distance and box metrics · `cell_id.py` ids ·
`tiling.py` initial grid layout on integer edges (cell cap, radius rows) · `grid.py` planner,
zoom table, split · `estimate.py` plan estimate and warning codes · `area.py` clip and distance ·
`nominatim.py` request parameters, response parsing, `choose_hit` · `geocoder.py` the port
implementation · `cache.py` in-memory cache · `config.py` settings.

## Design notes

- Cell edges are integers in micro-degrees, so the grid tiles exactly and ids survive a round
  trip through `double precision` columns.
- Resume reuses persisted cells; never re-plan an existing job (ids depend on area and options).
- An empty cell is a normal outcome; the planner splits only on `CollectResult.saturated`.

## Tests

`make test` (unit tests in `backend/tests/unit/coverage/`). No test touches the network: the
geocoder runs over `httpx.MockTransport` with the shared `FakeRateLimiter` and `FakeClock`.
