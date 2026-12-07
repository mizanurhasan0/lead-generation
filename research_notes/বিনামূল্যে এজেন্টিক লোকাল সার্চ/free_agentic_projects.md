# Free, open-source, self-hostable agentic search projects for a zero-cost local-business search (Dhaka lead tool)

Research date: 2026-12-07. Star counts, licences (SPDX), last push and latest release came from the public GitHub REST API (`api.github.com/repos/<owner>/<repo>`) on that date unless noted. The API rate limit stopped some lookups. Those projects have figures from their README pages, or are listed under Gaps.

## Self-hosted AI search engines that work with local LLMs (Perplexica/Vane, Morphic, Farfalle, LLocalSearch, SearXNG, Khoj, Open WebUI)

### Takeaway
None of these is built to query a private Postgres or a places database. All of them are "LLM + web meta-search (usually SearXNG) + answer synthesis" apps. The most reusable piece is **SearXNG run as a separate local service** behind its JSON API. It is AGPL, but calling it over HTTP from a separate process does not make the lead tool's code AGPL. Vane (formerly Perplexica, MIT) is the best maintained of the full apps and its patterns are worth copying, but it would need code changes to read LeadAtlas's Postgres.

### Cited Findings
- **Vane (formerly Perplexica)**: the repo is now `ItzCrazyKns/Vane`. About 38.4k stars, 4.3k forks, **MIT** licence. It supports local LLMs through Ollama, and its troubleshooting covers "Local OpenAI-API-Compliant Servers", so a llama.cpp `llama-server` endpoint should work, though llama.cpp is not named. It bundles SearxNG in Docker, or points at your own instance with `SEARXNG_API_URL`. It offers a developer search API. Sources are web, discussions and academic papers, with optional domain limits. The README says nothing about custom databases. No GitHub release is listed. — [GitHub Vane/Perplexica](https://github.com/ItzCrazyKns/Perplexica)
- **Morphic** (`miurla/morphic`): 9,401 stars, **Apache-2.0**, last push 2026-12-05, latest release v1.11.0 (2026-11-28). — [GitHub API / repo](https://github.com/miurla/morphic)
- **Farfalle** (`rashadphz/farfalle`): 3,540 stars, **Apache-2.0**, **last push 2024-09-27**, no releases. In practice it is unmaintained. — [GitHub](https://github.com/rashadphz/farfalle)
- **LLocalSearch** (`nilsherzig/LLocalSearch`): 5,928 stars, **Apache-2.0**, **archived** (read-only). Last release v0.2 was in April 2024. — [GitHub](https://github.com/nilsherzig/LLocalSearch)
- **SearXNG** (`searxng/searxng`): 40,280 stars, **AGPL-3.0**, very active (last push 2026-12-06). It does not publish GitHub releases; it uses rolling container images. — [GitHub](https://github.com/searxng/searxng)
- SearXNG API: `GET`/`POST` on `/` or `/search`, with `q` required. Add `format=json` for JSON output, but the format must be enabled under `search: formats` in `settings.yml`, or the instance returns 403. Many public instances turn JSON off, which is one reason to self-host. Optional parameters include `categories`, `language`, `pageno`, `time_range` and `safesearch`. — [SearXNG Search API docs](https://docs.searxng.org/dev/search_api.html)
- **Khoj** (`khoj-ai/khoj`): about 38.4k stars, **AGPL-3.0**. Last push 2026-08-02; latest release 2.0.0-beta.28 (2026-03-26). It is self-hostable, works with "any local or online LLM", and has llamacpp and offline-llm topics. It indexes documents (PDF, markdown, org, Word, Notion, images) but the README says nothing about databases. The README now promotes a separate project, "Pipali". — [GitHub Khoj](https://github.com/khoj-ai/khoj); [GitHub API](https://api.github.com/repos/khoj-ai/khoj)
- **Open WebUI**: 160,460 stars, last push 2026-12-07, release v0.13.5 (2026-11-25). The licence is BSD-3 up to v0.6.5. From v0.6.6 (2025-04-19) it adds a branding clause, and the project itself says it is **not OSI-approved**. Personal and business use is free if the "Open WebUI" branding is kept. Rebranding is allowed only for deployments with 50 or fewer users in a rolling 30 days, or with an enterprise licence. — [Open WebUI licence page](https://docs.openwebui.com/license); [GitHub API](https://api.github.com/repos/open-webui/open-webui)

### Inferences
- For LeadAtlas, these apps are best used as a **chat front-end or idea source**, not as the engine. The business data lives in Postgres (Google Maps scrape, Overture, Nominatim), and none of these apps queries a structured places table out of the box. A small custom agent with a "search_leads(SQL filters)" tool is a better fit than forking Vane.
- SearXNG and AGPL: the project bans GPL/AGPL Python packages as *imported* dependencies. Running SearXNG as its own Docker container or process and calling `http://localhost:8888/search?format=json` from the lead tool keeps the two programs separate; the tool only talks to it over the network. AGPL §13 obligations (offering source to network users) attach to whoever runs a *modified* SearXNG for others. For a personal, unmodified, local-only instance this is effectively a non-issue. Do **not** `pip install searx` and import its modules.
- Khoj is AGPL for the same reason. It is fine to run separately, but not to import, and it has no structured-DB connector, so it adds little here.
- Open WebUI is free for personal use. Its native web-search feature and tool and function plugins could serve as a ready-made chat UI pointed at llama.cpp, with a custom "LeadAtlas search" tool, but its licence is not OSI open source.
- Avoid Farfalle and LLocalSearch as foundations: one is stale and the other archived.

### Gaps
- I did not confirm whether Morphic supports Ollama or OpenAI-compatible local endpoints and SearXNG in its current release. Its early versions required hosted APIs (Tavily, OpenAI), so check the README before relying on it.
- Vane's latest release tag and date were not visible (the GitHub API returned "Moved Permanently" because of the rename).
- I did not check Open WebUI's web-search provider list or whether its tool plugins can call Postgres directly.
- No source showed any of these apps reading Overture or OSM places directly.

## Agent frameworks that work well with local small models (smolagents, Pydantic AI, LangGraph, LlamaIndex, Haystack, DSPy, CrewAI)

### Takeaway
All seven are permissively licensed (MIT or Apache-2.0) and actively maintained, so the licence policy allows importing any of them. The bottleneck is the **model**, not the framework. With llama.cpp, run `llama-server --jinja` with a model whose chat template llama.cpp handles natively (Qwen 2.5/Qwen3 via the Hermes format, or Llama 3.x). **Qwen3 8B (Q4_K_M, about 5 GB)** is the most consistently recommended small local tool-caller and fits in 16 GB of RAM. For a narrow task (parse query → fill filter schema → run SQL), a thin structured-output layer (Pydantic AI, or plain JSON-schema-constrained output) is more reliable than a multi-agent framework.

### Cited Findings
- Licences and activity (GitHub API, 2026-12-07):
  - **smolagents**: 30,709 stars, Apache-2.0, release v1.26.0 (2026-05-29), last push 2026-12-06. — [GitHub](https://github.com/huggingface/smolagents)
  - **Pydantic AI**: 21,578 stars, MIT, release v2.79.0 (2026-12-04). — [GitHub](https://github.com/pydantic/pydantic-ai)
  - **LangGraph**: 45,955 stars, MIT, last push 2026-12-07. — [GitHub](https://github.com/langchain-ai/langgraph)
  - **LlamaIndex**: 53,179 stars, MIT, release v0.14.26 (2026-11-13). — [GitHub](https://github.com/run-llama/llama_index)
  - **Haystack**: 27,181 stars, Apache-2.0, release v3.5.0 (2026-11-10). — [GitHub](https://github.com/deepset-ai/haystack)
  - **DSPy**: 39,416 stars, MIT, release 3.5.0 (2026-11-10). — [GitHub](https://github.com/stanfordnlp/dspy)
  - **CrewAI**: 61,611 stars, MIT, release 1.15.50 (2026-12-04). — [GitHub](https://github.com/crewAIInc/crewAI)
- **smolagents** has two agent types. `CodeAgent` writes its actions as Python code. `ToolCallingAgent` uses ordinary JSON tool calls. It is model-agnostic: local models run via Transformers or Ollama, and other providers via LiteLLM. It can load tools from MCP servers. Secure code execution is offered through Modal, Blaxel, E2B or Docker sandboxes. Its docs include a text-to-SQL how-to. — [smolagents docs](https://huggingface.co/docs/smolagents/index)
- **Pydantic AI** connects to any OpenAI-compatible endpoint through `OpenAIProvider(base_url=...)` or `OpenAICompatibleProvider`. Model profiles can be overridden for servers that behave differently. You can subclass `OpenAIChatModel.validate_completion()` to repair malformed responses, for example tool-call arguments sent as objects instead of strings, which is useful for quirky local servers. — [Pydantic AI OpenAI docs](https://pydantic.dev/docs/ai/models/openai/)
- **llama.cpp tool calling**: `llama-server` supports OpenAI-style `tools` on `/v1/chat/completions` when started with `--jinja`. It has native handlers for Llama 3.1/3.2/3.3, Functionary v3.x, Hermes 2/3, Qwen 2.5 (many Qwen templates map to Hermes 2 Pro), Mistral Nemo, FireFunction v2, Command R7B, DeepSeek R1 (work in progress), GPT-OSS and others. Unrecognised templates fall back to a "Generic" format, which costs more tokens and is less efficient; Gemma 2 and Phi-3/4 map to Generic. Parallel tool calls are off by default. Extreme KV-cache quantisation (`-ctk q4_0`) "can substantially degrade" tool calling. — [llama.cpp function-calling.md](https://github.com/ggml-org/llama.cpp/blob/master/docs/function-calling.md)
- **Docker's local tool-calling evaluation** (June 2025; 21 models, 3,570 cases, run on an M4 Max). Tool-selection F1: Qwen3 14B Q4_K_M 0.971; **Qwen3 8B F16 0.933 / Q4_K_M 0.919**; Llama 3.1 8B 0.835 (F16) / 0.793 (Q4); Qwen2.5 7B 0.753; Gemma 3 4B 0.733; Llama 3.2 3B 0.727; xLAM 8B 0.570; Watt Tool 8B 0.484. Hosted Claude 3 Haiku scored 0.933. Quantisation "had no significant effect" on accuracy. Qwen3 8B was judged the best balance of speed and accuracy. — [Docker blog](https://www.docker.com/blog/local-llm-tool-calling-a-practical-evaluation/)
- Other 2026 evaluations of mixed quality:
  - One agent benchmark scored Qwen3-8B Q8 at 92% but saw tool-call repetition loops with Q4. — [DEV Community](https://dev.to/kim_namhyun_e7535f3dc4c69/local-llm-agent-benchmark-comparing-6-models-in-real-world-scenarios-3ffb)
  - A March 2026 test of 13 local models ranked Qwen3.5 4B highest (97.5%). — [jdhodges.com](https://www.jdhodges.com/blog/local-llms-on-tool-calling-2026-pt1-local-lm/)
  - A guide calls Qwen3-4B-2507 the smallest reliable Qwen tool-caller, recommends 8B or larger, and advises grammar-constraining output below 8B. — [d-central.tech](https://d-central.tech/local-llm-agent-capability/)
  - An arXiv study found qwen3_4b at 37.8% vs 59.9% for the instruct-2507 variant, so the exact checkpoint matters. — [arXiv 2511.08042](https://arxiv.org/pdf/2511.08042)
  - The Docker and DEV results conflict on whether Q4 quantisation hurts. Treat this as unresolved and test both.

### Inferences
- Recommended stack for LeadAtlas (all free and permissive):
  - `llama-server --jinja` with a Qwen3-8B or Qwen3.5-class 4–9B instruct GGUF at Q4_K_M or Q5_K_M (about 5–6 GB, leaving room for Postgres and the scraper's Chromium on 16 GB).
  - Pydantic AI (MIT) for typed tool and structured output: a `LeadQuery` model with fields such as category, area, has_website and has_phone, plus a few tools (`search_db`, `geocode_area`, `scrape_maps`, `save_results`).
  - Alternative: smolagents `ToolCallingAgent`. Avoid `CodeAgent` with the local Python executor unless sandboxed, because it executes model-written code.
- For messy Bangla/English input, keep the LLM's job narrow: normalise the request into a fixed JSON schema (constrained by a JSON schema or GBNF grammar in llama.cpp), then run deterministic Python and SQL. Small models fail far less on "fill this schema" than on open-ended multi-step plans.
- DSPy (MIT) could later be used to optimise the parse prompt against a few dozen labelled Dhaka queries. LangGraph, CrewAI and Haystack add orchestration weight that a single-user CLI does not need.

### Gaps
- I found no benchmark of Bangla or Banglish query understanding for small local models. Qwen's multilingual coverage of Bengali should be tested directly.
- I found no head-to-head source comparing these frameworks with 3–8B models specifically. Framework-level reliability claims are inference, not cited.
- Pydantic AI's docs page did not explain ToolOutput vs NativeOutput vs PromptedOutput tradeoffs for weak models (the fetched page did not cover it).

## Text-to-SQL with local models (Vanna, LlamaIndex NLSQL, DB-GPT, WrenAI): can they answer "software firms near Gulshan with no website" safely?

### Takeaway
Technically yes: Vanna 2.0, DB-GPT and WrenAI all list PostgreSQL, and Vanna lists Ollama. But **Vanna's repo was archived on 2026-03-29**, and WrenAI has moved to a new "open-core plus agent" architecture with some commercial parts. Free-form text-to-SQL on a 4–8B model is the riskiest choice. A safer zero-cost design: the LLM fills a constrained filter schema, Python builds parameterised SQL, and if free-form SQL is ever allowed it runs under a read-only Postgres role, with statement timeouts, possibly via `postgres-mcp` in restricted mode.

### Cited Findings
- **Vanna**: MIT, 23,783 stars. The repo was "archived by the owner on Mar 29, 2026" and is now read-only; the last release was v2.0.2 (2026-02-02). The Vanna 2.0 README lists Ollama among supported LLMs and PostgreSQL among supported databases. It mentions row-level security, audit logs, per-user rate limiting, and SQL shown by default only to admin users, but the page does not say whether queries are enforced read-only. — [GitHub Vanna](https://github.com/vanna-ai/vanna); [GitHub API](https://api.github.com/repos/vanna-ai/vanna)
- **DB-GPT** (`eosphoros-ai/DB-GPT`): 20,381 stars, **MIT**, release v0.8.3 (2026-11-17), active. — [GitHub API](https://api.github.com/repos/eosphoros-ai/DB-GPT)
- **WrenAI** (`Canner/WrenAI`): 18,492 stars; GitHub reports the licence as NOASSERTION.
  - The README says the core engine, SDK and skills are Apache-2.0 ("free forever, and self-hostable"). The repo also contains AGPL-3.0 and CC-BY-4.0 licence files, and the README does not say which parts they cover.
  - Enterprise features (row/column-level security, GenBI UI, advanced audit) are commercial.
  - Postgres is supported: `pip install "wrenai[postgres,memory]"`.
  - The old Docker app is now "Wren GenBI Classic" on `legacy/v1`, with no new features or security fixes.
  - Questions are planned against a semantic layer (MDL: models, relationships, metrics, plus `instructions.md` and `queries.yml`). Queries are dry-plan validated before running.
  - It offers `wren ask --guided` for weaker agents.
  - The README does not say whether it supports local LLMs.
  - — [GitHub WrenAI](https://github.com/Canner/WrenAI); [GitHub API](https://api.github.com/repos/Canner/WrenAI)
- **smolagents** has an official text-to-SQL how-to example. — [smolagents docs](https://huggingface.co/docs/smolagents/index)
- **postgres-mcp** (`crystaldba/postgres-mcp`): MIT, about 3.5k stars.
  - Its "restricted mode" wraps SQL in **read-only transactions** and parses each statement with `pglast`, rejecting `COMMIT`/`ROLLBACK` so the agent cannot escape the transaction. The authors note that Postgres has no session-level read-only setting.
  - Caveats: unsafe procedural languages enabled on the database could bypass this. Only execution time is currently limited. HTTP/SSE transports have **no authentication**, so the authors advise binding to loopback and using a least-privilege role.
  - Tools include `list_schemas`, `get_object_details`, `execute_sql` and `explain_query`.
  - Postgres 15+ is supported.
  - LLM-based index tuning needs an OpenAI key; that part is optional and not needed here.
  - — [GitHub postgres-mcp](https://github.com/crystaldba/postgres-mcp)

### Inferences
- How the sample query would work: "software firms near Gulshan with no website" needs three things.
  1. Category matching. "software firm" must map to Google Maps categories and Overture categories, which have different taxonomies.
  2. Area resolution. Gulshan must resolve to a polygon, bbox or radius via Nominatim; the area names are fuzzy ("Gulshan 1/2", "গুলশান").
  3. `website IS NULL OR website = ''`.
  A small model writing raw SQL will often get step 1 or 2 wrong silently, for example by using `ILIKE '%software%'` on the wrong column or misspelling the area. Better: a fixed `search_leads(category_terms[], area_name, radius_m, has_website, has_phone)` tool. Python then geocodes the area with the existing Nominatim module and builds parameterised SQL (PostGIS `ST_DWithin` if PostGIS is available).
- Risks of free-form text-to-SQL:
  - Destructive or expensive queries.
  - Prompt injection through scraped text. Business names and descriptions from Maps are untrusted and get fed back to the LLM.
  - Hallucinated columns.
  - Silent wrong answers, which matter more than errors.
- Mitigations:
  - A dedicated `leadatlas_ro` role with `GRANT SELECT` on specific views only.
  - `ALTER ROLE ... SET default_transaction_read_only = on` and `statement_timeout`.
  - A query allowlist, or SQL parsing (for example with `sqlglot` (MIT) or `pglast`).
  - A row `LIMIT`.
  - Showing the generated SQL or filters to the user before saving.
  - The save step should be a separate, non-LLM-generated write path.
- Vanna (archived) and WrenAI (shifting architecture, mixed licence files) are poor dependencies to adopt in late 2026. DB-GPT is MIT and active but heavyweight: a full platform rather than a library.

### Gaps
- I did not verify DB-GPT's local-LLM (llama.cpp/Ollama) setup or its SQL safety features in its docs.
- I did not check the LlamaIndex `NLSQLTableQueryEngine` docs for read-only safeguards. As far as I know it executes the generated SQL directly, but this is unverified.
- I found no measured text-to-SQL accuracy for 4–8B local models on a schema like this one.
- The reason for Vanna's archival and any successor project were not stated on the repo page.

## Free local-business/places agents and MCP servers needing no paid API (OSM/Overpass MCP, gosom/google-maps-scraper, Overture tools)

### Takeaway
Three no-key building blocks are worth reusing: **gosom/google-maps-scraper** (MIT, with a built-in `-mcp` stdio mode, REST API and Postgres support), **cyanheads/openstreetmap-mcp-server** (Apache-2.0, Nominatim + Overpass, configurable to self-hosted endpoints), and the Overture data LeadAtlas already imports. All are free. The costs are rate limits and ToS on public Google, Nominatim and Overpass endpoints, not money.

### Cited Findings
- **gosom/google-maps-scraper**: 8,665 stars, **MIT**, release v1.30.1 (2026-11-28), last push 2026-12-04. — [GitHub API](https://api.github.com/repos/gosom/google-maps-scraper)
  - **MCP mode**: run the binary with `-mcp` (stdio), for example `claude mcp add --transport stdio ... -- "$gmaps_bin" -mcp`. Detailed mode needs a one-time Playwright browser install (`PLAYWRIGHT_INSTALL_ONLY=1`).
  - Web UI and REST API via `-web` on `:8080`, with OpenAPI docs at `/api/docs`.
  - PostgreSQL via `-dsn`, for distributed scraping.
  - Extracts name, category, address, phone, website, hours, rating, review count, lat/lon, place ID and CID, among others (37 CSV columns).
  - Email extraction is optional (`-email`): it checks the site plus up to three contact/about pages.
  - Proxy support.
  - The README warns that "Unauthorized scraping may violate terms of service".
  - Fast mode is not a complete directory.
  - **Anonymous telemetry is on by default**; disable it with `DISABLE_TELEMETRY=1`.
  - The core is free; there is an optional SaaS edition, and paid setup is offered.
  - — [GitHub gosom](https://github.com/gosom/google-maps-scraper)
- **cyanheads/openstreetmap-mcp-server**: **Apache-2.0** code; map data is **ODbL**. TypeScript, needing Bun ≥1.4.4 or Node ≥24. No API key.
  - Six tools: search_places (geocode), reverse_geocode, lookup_objects, **query_nearby** (POIs within a radius), **query_bbox**, query_raw (Overpass QL).
  - `OSM_NOMINATIM_BASE_URL` / `OSM_OVERPASS_BASE_URL` can point at self-hosted instances, and Overpass failover is configurable.
  - Small project: about 10 stars, 177 commits.
  - — [GitHub cyanheads](https://github.com/cyanheads/openstreetmap-mcp-server)
- Other OSM MCP options, from a directory search; licences and activity not verified:
  - **Rusty0508/overpass-mcp**: Python 3.11+, Overpass + Nominatim, no keys.
  - **GRABOSM/osm-mcp**: about 30 tools.
  - **pipeworx-io/mcp-overpass**: MIT, but routed through the Pipeworx gateway.
  - **cdutsov/overpass-mcp**: a hosted overpass.ch server that needs a free account and API key, so it is not fully local.
  - — [Glama Rusty0508](https://glama.ai/mcp/servers/Rusty0508/overpass-mcp); [mcpservers cdutsov](https://mcpservers.org/servers/cdutsov/overpass-mcp); [Glama GRABOSM](https://glama.ai/mcp/servers/@GRABOSM/osm-mcp/tree/963db61c53455618a435549726a25e33f12423c9)
- **postgres-mcp** (above) can expose LeadAtlas's own Postgres to any MCP-capable agent in read-only mode. — [GitHub postgres-mcp](https://github.com/crystaldba/postgres-mcp)
- smolagents can load tools directly from MCP servers (`ToolCollection.from_mcp`). — [smolagents docs](https://huggingface.co/docs/smolagents/index)

### Inferences
- LeadAtlas already has its own Maps scraper. gosom is useful mainly as a **reference or alternative backend**: it is a Go binary, so it is not a Python import and the licence policy does not apply, and its MCP and REST endpoints could be called as a "fresh scrape" tool when the local DB has too few hits. Disable its telemetry.
- An OSM MCP server or direct Overpass queries give a free cross-check source for Dhaka POIs (`office=it`, `shop=*`, `amenity=*`) with phone and website tags where mapped. OSM coverage of Dhaka businesses is probably thinner than Google's (not verified here).
- MCP servers make sense if an MCP-capable local client is used (for example smolagents or Pydantic AI, both of which can consume MCP tools). For a plain Python app, calling Nominatim, Overpass and Postgres directly from Python functions is simpler and avoids Node/Bun runtimes.

### Gaps
- I could not fetch GitHub API stats for `jagan-shanmugam/open-streetmap-mcp`, `NERVsystems/osmmcp` and `OvertureMaps/overturemaps-py` (API rate limit hit).
- I found no Overture-specific MCP server or agent in this pass.
- I did not verify the licences of the Rusty0508 and GRABOSM servers.
- I have no data on OSM POI completeness for Dhaka.

## Zero-cost hosting/running considerations (everything local vs free tiers)

### Takeaway
Everything needed can run locally on the M4/16 GB machine at zero cost: llama.cpp with a 4–8B GGUF, Postgres, optional SearXNG in Docker, the existing scraper, and the Nominatim public API, or self-hosted for Bangladesh only. Free hosted tiers are unnecessary and add data-sharing and limit risks.

### Cited Findings
- Qwen3 8B Q4_K_M is about 5 GB, and quantisation had no significant tool-calling accuracy cost in Docker's evaluation. Average agent-loop latency was about 84 s for 8B F16 on an M4 Max, so expect slower on the M4 base. — [Docker blog](https://www.docker.com/blog/local-llm-tool-calling-a-practical-evaluation/)
- llama-server exposes an OpenAI-compatible API, so every framework above can target `http://localhost:8080/v1` without paid keys. — [llama.cpp function-calling.md](https://github.com/ggml-org/llama.cpp/blob/master/docs/function-calling.md)
- Self-hosting SearXNG avoids public instances, many of which disable the JSON format. — [SearXNG Search API docs](https://docs.searxng.org/dev/search_api.html)
- The OSM MCP server can point at self-hosted Nominatim and Overpass, which avoids public-endpoint rate limits. — [GitHub cyanheads](https://github.com/cyanheads/openstreetmap-mcp-server)
- gosom telemetry is on by default (`DISABLE_TELEMETRY=1`). — [GitHub gosom](https://github.com/gosom/google-maps-scraper)
- Open WebUI is free for personal use with its branding intact. — [Open WebUI licence](https://docs.openwebui.com/license)

### Inferences
- Memory budget on 16 GB unified memory, estimated rather than measured:
  - 8B Q4 model: about 5–6 GB, plus 1–2 GB of KV cache at an 8k context.
  - Postgres: under 1 GB.
  - Chromium for scraping: about 1–2 GB.
  - SearXNG container: about 0.3–0.5 GB.
  - macOS: about 4 GB.
  - This fits, but run the scraper and a larger model at different times. A 4B model (Qwen3-4B-2507 or Qwen3.5-4B) is the fallback if latency or RAM is tight.
- Keep KV-cache quantisation at default or q8 rather than q4, per llama.cpp's warning about tool-calling degradation.
- Free cloud LLM tiers (Groq, Gemini, OpenRouter free models, etc.) are "zero money" but send lead data off-machine and have rate and ToS limits. They were not researched here; treat them as an optional fallback only.
- Licence policy summary:
  - Can be imported (MIT/Apache): smolagents, Pydantic AI, LangGraph, LlamaIndex, Haystack, DSPy, CrewAI, DB-GPT, Vanna (archived), postgres-mcp, Vane, Morphic.
  - Separate services only (AGPL): SearXNG, Khoj.
  - Separate binaries or services (licence policy not triggered): gosom (Go binary, MIT), the OSM MCP server (TypeScript, Apache-2.0).
  - Special case: Open WebUI (custom BSD with a branding clause, not OSI).

### Gaps
- I did not benchmark actual tokens per second for Qwen3-8B on a base M4 with 16 GB; no source was found for that exact configuration.
- I did not research self-hosting Nominatim or Overpass with a Bangladesh-only extract (disk, RAM, import time).
- I did not compare free hosted LLM tier limits as of December 2026.
