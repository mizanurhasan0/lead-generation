# Agentic local business search: architecture patterns and open-source projects (for LeadAtlas, Dhaka)

## 1. Which architecture: one tool-use loop, planner/executor, or a fixed pipeline with an LLM only for parsing?

### Takeaway
For LeadAtlas the cheapest and most reliable choice is a **fixed workflow**. One LLM call (strict JSON schema / structured output) turns the Bangla/English/typo request into a typed `SearchSpec`. Deterministic Python code then runs: local SQL first, scrapers or importers only if needed, normalization, dedup, and upsert. Anthropic's own guidance supports this: prefer workflows over autonomous agents for well-defined tasks. A free-form agent loop is optional and belongs only at the edges, for example to clarify an ambiguous request or to decide whether to widen a search.

### Cited Findings
- Anthropic separates **workflows**, where LLMs and tools are "orchestrated through predefined code paths", from **agents**, where the LLM directs its own process and tool use. The advice is to start with the simplest solution and add complexity only when it demonstrably improves outcomes. Workflows suit well-defined tasks that need predictability. Agents trade latency and cost for performance on open-ended tasks — [Anthropic, Building effective agents](https://www.anthropic.com/engineering/building-effective-agents)
- The named patterns are: prompt chaining with programmatic "gates" between steps, routing (classify the input, then send it to a specialized prompt or a smaller model), parallelization (sectioning or voting), orchestrator-workers, evaluator-optimizer, and autonomous agents — [Anthropic, Building effective agents](https://www.anthropic.com/engineering/building-effective-agents)
- Tool design (the agent-computer interface, "ACI"): write tool descriptions like docstrings for a junior developer, with examples, edge cases, and clear boundaries between tools. "Poka-yoke" the arguments so mistakes are hard to make — [Anthropic, Building effective agents](https://www.anthropic.com/engineering/building-effective-agents)
- Claude supports **JSON outputs** (format control) and **strict tool use** (`strict: true` in the tool definition). Strict tool use applies grammar-constrained sampling so tool inputs always validate against the schema. The two can be combined in one request — [Claude docs: Structured outputs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs); [Claude docs: Strict tool use](https://platform.claude.com/docs/en/agents-and-tools/tool-use/strict-tool-use)
- Schema limits exist. Bedrock docs cite a maximum of 12 optional properties across all nested objects. This figure comes from AWS and has not been verified on the Claude API page — [AWS Bedrock structured output](https://docs.aws.amazon.com/bedrock/latest/userguide/structured-output.html)
- Status conflict: the 2025 announcement called structured outputs a public beta for Sonnet 4.5 and Opus 4.1, while the current platform page appears GA — [Claude blog](https://claude.com/blog/structured-outputs-on-the-claude-developer-platform); [Claude docs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs)
- **Pydantic AI** has three output modes. "Tool Output" is the default: the schema becomes a special output tool. "Native Output" uses the provider's structured-output feature. "Prompted Output" is the least reliable. Pydantic validates the returned data and asks the model to retry when validation fails. Output validators can raise `ModelRetry`, and the default output retry budget is 1 — [Pydantic AI docs: Output](https://pydantic.dev/docs/ai/core-concepts/output/)

### Inferences
- Recommended pipeline, as plain async Python:
  1. `parse(query) -> SearchSpec` with a single structured-output call. Suggested fields: `category_terms[]` (English plus Bangla synonyms), `area` (e.g. "Gulshan"), `city` (default "Dhaka"), `country` ("BD"), `near_me: bool`, `filters` (`has_website: bool|null`, `has_phone: bool|null`), `sort` ("distance"|"relevance"), `limit`, `language_detected`, `needs_clarification: str|null`.
     Example 1: "gulshan e resturant jader website nai" → `{category_terms:["restaurant","রেস্টুরেন্ট"], area:"Gulshan", has_website:false}`.
     Example 2: "nearest software firm in Dhaka" → `{category_terms:["software company","IT company"], near_me:true, sort:"distance"}`.
  2. `geocode(area)` against a local gazetteer table of Dhaka areas (Gulshan, Banani, Dhanmondi, Mirpur…) with known centroids. Fall back to Nominatim only on a miss.
  3. `search_local(spec)`, i.e. SQL against the existing leads board.
  4. If there are too few results, `fetch_new(spec)`, which calls the existing `leadatlas search` scraper and/or the Overture import for that bbox and category.
  5. `normalize → dedup → upsert`.
  6. Return the rows plus provenance.
  This is "prompt chaining with gates" plus "routing". Only step 1 needs an LLM, so the cost is about one small-model call per query, and a small model (Haiku-class) is enough for parsing.
- The model never sees a "write to DB" tool. Writes are made by code from tool results only (see section 3).
- Only add an agent loop (Claude tool runner / Pydantic AI agent / LangGraph) later, if you want behaviours like "results are thin, try synonyms or the neighbouring area". Even then, bound it: at most N tool calls, and a whitelist of tools (`search_local`, `fetch_new`, `geocode`). Without a bound, each slow browser scrape multiplies cost and latency.
- Typo, Bangla, and Banglish handling fits the LLM parse step better than rules. Keep a deterministic synonym map (e.g. "resturant/রেস্টুরেন্ট/restaurent → restaurant") as a cheap pre- and post-processor, and as a fallback when no API key is set.
- Pydantic AI fits an async Python codebase and handles validation and retries natively. The Anthropic SDK with `strict: true` plus a Pydantic model is equally viable and has fewer dependencies.

### Gaps
- I found no published benchmark comparing parse accuracy on Bangla/Banglish place queries across models. It should be tested on a small labelled set of the user's own queries.
- Exact current Claude schema limits and pricing were not verified (check the claude-api docs at build time).

## 2. How should "nearest" be handled?

### Takeaway
Resolve a reference point first: browser geolocation if the user allows it, otherwise the geocoded named area, otherwise the city centroid. Then let Postgres sort by distance. With PostGIS, use the KNN `<->` operator plus `ORDER BY ... LIMIT`, backed by a spatial index. Without PostGIS, a haversine expression with a bounding-box prefilter works at Dhaka-scale row counts.

### Cited Findings
- The browser Geolocation API works only in secure contexts (HTTPS). `getCurrentPosition()` triggers a permission prompt unless permission is already granted or denied. The Permissions API reports `granted`, `denied`, or `prompt` — [MDN Geolocation API](https://developer.mozilla.org/en-US/docs/Web/API/Geolocation_API)
- MDN does not mention localhost. Browsers generally treat localhost as potentially trustworthy, but that is general browser behaviour, not stated on that page — [MDN Geolocation API](https://developer.mozilla.org/en-US/docs/Web/API/Geolocation_API)
- PostGIS `<->` is an index-assisted "order by distance" operator. With `ORDER BY geom <-> point LIMIT N` it returns the N nearest rows without a max-distance cutoff. For a per-row nearest join, use `CROSS JOIN LATERAL (... ORDER BY <-> LIMIT 1)`. For geography, `<->` gives sphere distance, while `ST_Distance(geography, geography)` gives the more accurate spheroidal distance. Use `EXPLAIN` to confirm the index is used — [PostGIS workshop: KNN](https://postgis.net/workshops/postgis-intro/knn.html)
- Google's Maps MCP `search_places` accepts a `location_bias` parameter, and `compute_routes` returns real travel distance and duration — [Google Maps agent tools MCP reference](https://developers.google.com/maps/ai/grounding-lite/reference/mcp)
- The OSM MCP server exposes `reverse_geocode` and `query_nearby` (features within a radius of a point). It defaults to public Nominatim, rate-limited to about 1 request per second — [cyanheads/openstreetmap-mcp-server](https://github.com/cyanheads/openstreetmap-mcp-server)

### Inferences
- Order of precedence for the point: (a) browser coordinates from the lead board UI, sent in the API call; (b) the `area` from the parsed spec, looked up in a local `areas` table (name variants in Bangla and English → lat/lng, plus a radius such as 1.5–3 km); (c) the Dhaka centroid with a "showing city-wide" note.
- "Nearest" without coordinates and without an area should not invent a location. Fall back to (c) and say so in the UI.
- Show straight-line distance, and label it as such. Road distance in Dhaka traffic differs a lot, and routing APIs cost money.
- For "in Gulshan", filter by radius around the area centroid, or by an area polygon if one is available, rather than trusting the free-text address. Scraped addresses in Dhaka are inconsistent.
- Make sure rows store `lat`/`lng` (or a `geography(Point)`) with a GiST index. If PostGIS is not installed, the `earthdistance`/`cube` extensions or plain haversine SQL are enough for tens of thousands of rows.

### Gaps
- I did not verify whether the user's Postgres has PostGIS. The codebase should be checked.
- No source quantified browser geolocation accuracy on desktop (Wi-Fi/IP based) in Dhaka.

## 3. Grounding (never inventing businesses) and deduplication

### Takeaway
The LLM may only produce the query spec, and optionally a summary. Every row written to Postgres must come from a tool or source payload: scraper JSON, an Overture record, or an OSM element, with a `source`, a `source_id`, and the raw payload. Dedup works best as a scored match, not a single rule. Use a source ID when one exists, then the normalized phone, then name similarity weighted down for common words, plus distance thresholds that depend on category and density.

### Cited Findings
- Hootenanny's POI-to-POI conflation (NGA, open source) works like this:
  - **Candidates:** two POIs from different inputs that fall within a per-type search radius. Examples: `amenity` 200 m, `historic` 200 m, `place=village` 3000 m, `place=city` 5000 m.
  - **Closeness:** points within 20% of the radius count as weak evidence.
  - **Scoring:** strong evidence adds 1.0 and weak evidence adds 0.5. A score of 0.5 or less is a miss, 0.5–1.9 goes to review, and 1.9 or more is a match.
  - **Type:** similar types (from an `isA`/`similarTo` graph) count as strong evidence.
  - **Names:** common words get low weight via a word-frequency dictionary.
  - **Address and phone:** not used.

  — [Hootenanny PoiToPoiConflation](https://github.com/ngageoint/hootenanny/blob/master/docs/algorithms/PoiToPoiConflation.asciidoc)
- Meta's places dedup paper warns that high string similarity can still mean different places, for example two different stores in the same mall with a short edit distance — [Facebook Research: Deduplicating a places database](https://research.facebook.com/file/353516043039579/deduplicating-a-places-database.pdf)
- Patent literature scores pairs with multiple signals: name-embedding distance, modified Levenshtein, geohash distance, and Jaccard similarity of canonicalized addresses. Another patent notes that fixed distance thresholds should adapt to density, because in dense cities nearby same-type POIs can be distinct — summarized via search results ([USPTO 11561943](https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/11561943); [USPTO 12493590](https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/12493590)). I only saw snippets, not the full text.
- A 2023 review in *Computers, Environment and Urban Systems* (CEUS) surveys POI conflation methods — [Hu et al. 2023 CEUS](https://www.acsu.buffalo.edu/~yhu42/papers/2023_CEUS_POIConflation.pdf)
- No authoritative default thresholds exist. Calibrate on a labelled sample, trading false merges against missed duplicates — [SafeGraph glossary: Deduplication](https://www.safegraph.com/glossary/deduplication/)
- Google's Maps MCP requires grounded output to be attributed using the returned `attribution` field. Its `save_to_maps_url` links must not be constructed by hand — [Google Maps agent tools MCP reference](https://developers.google.com/maps/ai/grounding-lite/reference/mcp)
- Overture Places has a 0–1 `confidence` score, the primary tool for filtering suspect records — [Overture Places guide](https://docs.overturemaps.org/guides/places); [Earth Engine catalog](https://developers.google.com/earth-engine/datasets/catalog/overture-maps_places_place)

### Inferences
- Grounding rules to put in code:
  - The upsert function takes only typed `SourceRecord` objects produced by adapters (`gmaps_scraper`, `overture`, `osm`). There is no code path from LLM text to a row.
  - Store `source`, `source_id` (Google `place_id`/CID, Overture `id`, OSM `type/id`), `fetched_at`, and `raw jsonb`.
  - If an LLM summary is shown, it may only reference row IDs that were returned. Validate this, and drop unknown IDs.
  - Never let the LLM "fill in" a phone or website. Missing means null.
- Suggested LeadAtlas dedup ladder:
  1. Same `(source, source_id)` → update.
  2. The same normalized E.164 phone (BD mobiles are `+8801XXXXXXXXX`) within about 300 m → match. Shared switchboard numbers are a risk, so also require weak name similarity.
  3. Name similarity on normalized names → match or review, depending on distance. Normalize by lowercasing, stripping "ltd/limited/pvt/restaurant/রেস্টুরেন্ট/& co", transliterating Bangla to Latin, and using rapidfuzz `token_set_ratio`. Thresholds:
     - ≥90 and ≤100 m → match.
     - ≥80 and ≤50 m → match.
     - 70–90 within 200 m → "review".
  4. The same website domain, ignoring generic hosts such as facebook.com → strong evidence.

  Dhaka is very dense, so radii should be small, nearer 50–150 m than Hootenanny's 200 m for amenities. All numbers above are starting points to calibrate, not sourced constants.
- Merge policy: keep one canonical lead with a `lead_sources` child table holding a row per source. Field-level precedence: phone/website from the freshest source that has the field; coordinates from Google over Overture over OSM. Never overwrite a non-null value with null.
- `pg_trgm` similarity in SQL can produce the candidate set (name `%` operator plus distance), with Python rapidfuzz doing the final scoring.

### Gaps
- I found no published dedup thresholds tuned for South Asian or Bangla business names, or for mixed-script names.
- I did not find an off-the-shelf Python library dedicated to POI conflation that is maintained and lightweight. Hootenanny is heavy C++/JS.

## 4. Search the local database first, fetch new data only when needed

### Takeaway
No public source standardizes this pattern, but it falls out of the workflow design. Run the SQL query first, return it immediately, and trigger a scrape or import only below a threshold or when the data is stale. Run that fetch as a background job whose progress the UI can poll, then re-run the same SQL. Cache by a normalized query key to avoid re-scraping.

### Cited Findings
- gosom/google-maps-scraper exposes a job-based REST API: `POST/GET /api/v1/jobs`, `GET/DELETE /api/v1/jobs/{id}`, and `/download`, with an OpenAPI 3.0.3 spec. It also supports a Postgres-backed distributed mode (`-dsn`, `-produce`) — [gosom/google-maps-scraper](https://github.com/gosom/google-maps-scraper). This is a model for treating slow scrapes as async jobs.
- OSM MCP server caching for reference: Nominatim results 60 min, Overpass 10 min. Public Overpass allows one concurrent query per user — [cyanheads/openstreetmap-mcp-server](https://github.com/cyanheads/openstreetmap-mcp-server)
- Google Places API terms allow lat/lng to be cached for at most 30 consecutive days. `place_id` may be cached under the Places API Policies. The pages found are archived versions, so re-check the current terms — [Maps Service Terms (archive 2025-05-01)](https://cloud.google.com/archive/maps-platform/terms/maps-service-terms-20250501)
- Overture's release 2026-10-21.0 has about 276,520 places for Bangladesh, per an **unofficial** index. Not audited — [openplacesapi.com coverage](https://openplacesapi.com/coverage.md)

### Inferences
- Suggested decision rule:
  - Local results ≥ `min_results` (e.g. 20) and the newest `fetched_at` for that category and area is younger than N days → local only.
  - Otherwise, enqueue `fetch_new`.
  - Store a `search_runs` table with `(query_key, area, category, ran_at, sources, new_rows, dup_rows)` so repeated queries skip fetching.
- Source order for Dhaka:
  1. Local DB.
  2. Overture: a cheap bulk import that should already be loaded for Dhaka's bbox, so it is effectively local.
  3. The Google Maps browser scraper: slow but has the best phone and website coverage.
  4. OSM Overpass: free but sparse for phone and website in Dhaka.
- The has-website=false filter ("jader website nai") must distinguish "known no website" from "unknown". Overture/OSM often just lack the field. Only the scraper, which sees the full listing, can reasonably say "no website".
- Compliance: the user's Google Maps browser scraping and storing Google-derived data conflict with Google's terms. This is not legal advice, but it is worth noting even for personal use. Overture (CDLA/ODbL components) and OSM (ODbL) are cleaner to store.

### Gaps
- I found no engineering write-up that benchmarks "local-first then fetch" thresholds for lead tools. The thresholds above are design suggestions.
- I did not fetch the current Google Places API Policies page, so the exact `place_id` caching wording is unconfirmed.

## 5. Existing open-source projects for agentic lead generation and local business search

### Takeaway
No mature, Python, Postgres-native "agentic local lead search" project exists to adopt wholesale. The most reusable pieces are:
- **gosom/google-maps-scraper** (MIT, ~8.7k stars, Go), which has a built-in MCP server and a REST job API.
- **kaymen99/google-maps-lead-generator** (small Python project) for the website-enrichment pattern.
- **Nimble's LangGraph lead-gen cookbook** as a ReAct-agent reference.

The rest are mostly n8n templates or commercial Apify actors.

### Cited Findings
- **gosom/google-maps-scraper**:
  - Stats: 8.7k stars, 1.4k forks, 363 commits, 59 open issues, MIT licence, written in Go (needs Go 1.27.4+).
  - Output: CSV with 37 columns (title, phone, website, review_rating, emails with `-email`), or JSON Lines.
  - Agent support: a built-in stdio **MCP server** for Claude Code, Codex, and other clients, plus an optional agent skill.
  - Also: a web UI on :8080, a REST API with OpenAPI, Postgres-backed distributed mode, and Go-only custom writer plugins. No Python SDK.

  — [GitHub](https://github.com/gosom/google-maps-scraper)
- **kaymen99/google-maps-lead-generator**:
  - Stats: about 70 stars and 8 commits. Licence not stated on the page. Last pushed around June 2025 per a directory listing.
  - Pipeline: Serper Maps API for listings (`places_api.py`), then a Playwright site scraper (`web_scraper.py`), then LLM extraction of emails, socials, and contacts via OpenRouter (`business_info.py`), then Excel export. Includes a Streamlit UI.

  — [GitHub](https://github.com/kaymen99/google-maps-lead-generator); [ecosyste.ms](https://awesome.ecosyste.ms/projects/github.com%2Fkaymen99%2Fgoogle-maps-lead-generator)
- **Nimble LangChain/LangGraph lead-gen cookbook**: a LangGraph ReAct agent takes Google Maps search results, visits each business website to extract emails, hours, and a description, then scores leads. The dataset is on GitHub. It depends on Nimble's commercial APIs — [Nimble cookbook](https://www.nimbleway.com/cookbooks/langchain-lead-gen)
- **ladesai123/LangGraph-Lead-Generation**: 7 LangGraph agents that find prospects, write emails with Gemini, and send them via SendGrid. It is general B2B outreach, not local search. Licence and activity were not verified — [GitHub](https://github.com/ladesai123/LangGraph-Lead-Generation)
- **xCodeWraith/GoogleMapAIagent**: a conversational B2B lead agent delivered as two n8n workflow JSON files for self-hosted n8n — [sourcepulse](https://www.sourcepulse.org/projects/20230959)
- n8n template "Local business lead discovery and enrichment agent" — [n8n #15411](https://n8n.io/workflows/15411-local-business-lead-discovery-and-enrichment-agent/)
- Many results (Apify "Local Lead Generation Agent", LeadHunter, B2B scrapers) are hosted commercial actors, not OSS — [Apify local-lead-generation-agent](https://apify.com/apify/local-lead-generation-agent/api/openapi)
- A DEV article builds an AI sales agent on OpenAI plus the Outscraper Google Maps API. It recommends structuring searches as category + city + state + country — [DEV: Outscraper agent](https://dev.to/mserapinchavez/building-an-ai-sales-agent-with-openai-and-the-outscraper-google-maps-api-4h1)

### Inferences
- LeadAtlas already has its own scraper, so the most useful things to borrow are:
  - gosom's **job model** (submit, poll, download) and its **output field list**, as a checklist for the scraper's schema.
  - kaymen99's **enrichment stage** (visit the website, then have an LLM extract emails and socials), as a later optional step. It is grounded, because extraction happens from fetched HTML.
  - Optionally, gosom itself as a second scraper backend via its REST API or Docker, if the user's own scraper breaks. It runs as a sidecar and its JSONL output feeds the same normalizer.
- LangGraph or CrewAI add little for a single-user, single-step parse workflow. Their value appears only with multi-step autonomous enrichment.

### Gaps
- Star counts and last-commit dates for kaymen99, ladesai123, and xCodeWraith are not fully verified (directory pages only, or partial). Re-check before relying on them.
- I found no OSS project specifically for Bangladesh or Bangla-language local business search.

## 6. MCP servers for Google Maps, OSM, and places

### Takeaway
Options in late 2026:
- **Google's official hosted Maps MCP** (`mapstools.googleapis.com/mcp`), which needs a Cloud project, auth, and billing.
- **gosom's scraper MCP**, local, no API key.
- Several **OSM/Overpass MCP servers** (cyanheads TS, Rusty0508 Python, overpass.ch hosted).
- Community Google Places MCPs (arthurkatcher Python `gmaps-mcp`, etc.).

The original `@modelcontextprotocol/server-google-maps` is archived and deprecated. For LeadAtlas, MCP is only useful if the user wants to drive searches from Claude Desktop or Claude Code. The in-app agent can call the same Python functions directly.

### Cited Findings
- **Google Maps agent tools MCP** (`https://mapstools.googleapis.com/mcp`):
  - Tools: `search_places` (text_query, location_bias, language_code, region_code, page_size 1–10, default 5), `lookup_weather`, `compute_routes`, `search_along_route`, `resolve_names`, `resolve_maps_urls`.
  - Requires enabling MCP servers and auth in Google Cloud.
  - Attribution is required.
  - `page_size` above 5 and extended details raise cost and latency.
  - The page does not state pricing or GA status.

  — [Google Developers MCP reference](https://developers.google.com/maps/ai/grounding-lite/reference/mcp)
- **`@modelcontextprotocol/server-google-maps`**: moved to `modelcontextprotocol/servers-archived`. The npm package is deprecated (latest 0.6.2), with no security guarantees. Still listed on Docker Hub as `mcp/google-maps (Archived)` — [npm](https://npmjs.com/package/@modelcontextprotocol/server-google-maps); [archive README via glama](https://glama.ai/mcp/servers/@modelcontextprotocol/servers-archived/blob/9be4674d1ddf8c469e6461a27a337eeb65f76c2e/README.md)
- **gosom/google-maps-scraper**: a built-in stdio MCP server. The client starts the scraper itself, so no web UI is needed — [GitHub](https://github.com/gosom/google-maps-scraper)
- **arthurkatcher/google-maps-mcp** (`gmaps-mcp`, Python, `uvx gmaps-mcp`): place search, details, and geocoding via the Google API — [ecosyste.ms listing](https://awesome.ecosyste.ms/projects/github.com%2Farthurkatcher%2Fgoogle-maps-mcp)
- **manavsiddharthgupta/google-places-mcp** (TypeScript): Places search, details, and nearby. Last push May 2025, possibly stale — [ecosyste.ms](https://awesome.ecosyste.ms/projects/github.com%2Fmanavsiddharthgupta%2Fgoogle-places-mcp)
- **david-pivonka/google-maps-mcp-server** — [mcpservers.org](https://mcpservers.org/servers/github-com-david-pivonka-google-maps-mcp-server)
- **Apify Google Maps MCP**, hosted and commercial — [Apify](https://apify.com/mcp/google-maps-mcp-server)
- **cyanheads/openstreetmap-mcp-server**:
  - Stats: Apache-2.0, TypeScript (Bun/Node), about 10 stars, 177 commits.
  - Six tools: search_places, reverse_geocode, lookup_objects, query_nearby, query_bbox, and query_raw (Overpass QL).
  - Usage limits: respects Nominatim's 1 req/s and Overpass's one concurrent query per user, and requires an `OSM_USER_AGENT`.
  - A public hosted instance needs no key.

  — [GitHub](https://github.com/cyanheads/openstreetmap-mcp-server)
- **Rusty0508/overpass-mcp** (Python): typed access to Overpass and Nominatim, no key — [glama](https://glama.ai/mcp/servers/Rusty0508/overpass-mcp)
- **overpass.ch** hosted Overpass MCP (free account API key); **cdutsov/overpass-mcp**; **Pipeworx mcp-overpass** (npx) — [mcpservers.org overpass-mcp](https://mcpservers.org/servers/cdutsov/overpass-mcp); [vibehackers](https://vibehackers.io/mcp/overpass)
- **ni-c/osm-mcp** — [README](https://raw.githubusercontent.com/ni-c/osm-mcp/HEAD/README.md)

### Inferences
- A cheap win: expose LeadAtlas itself as a small MCP server with the Python `mcp` SDK / FastMCP, offering `search_leads`, `fetch_new_leads`, and `geocode_area`. The user could then also use Claude Desktop or Claude Code as the "agent", without building a chat UI first. Grounding still holds, because the tools write to the DB, not the model.
- The Google hosted MCP is the cleanest licensed Google source, but it costs money per call and is constrained by Google's storage terms. Storing results as leads may conflict with caching rules (see section 4).
- OSM/Overpass MCPs are free but sparse on phone and website in Dhaka (not quantified). They are better for area geocoding (Nominatim) than for leads.

### Gaps
- I did not verify GitHub stars or licences for arthurkatcher, manavsiddharthgupta, david-pivonka, Rusty0508, or ni-c. They came from directory listings only.
- Google's Maps MCP pricing and GA status were not on the reference page.
- I found no comparison of phone and website completeness across Google, Overture, and OSM specifically for Dhaka.
