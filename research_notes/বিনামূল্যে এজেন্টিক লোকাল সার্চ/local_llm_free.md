# Free, locally-run LLM for messy Bangla/Banglish/English local-business search → strict JSON (Apple M4, 16 GB)

Researched 2026-12-07. Local machine check: `llama-server --version` gives `version: 0.7.0 (build 11669, commit 620d2225c) ... Darwin arm64`; `hw.memsize` = 17179869184 (16 GB). Items marked [unverified] come from background knowledge and were not confirmed against a source in this session.

## 1. Which runtime on Apple Silicon gives guaranteed-valid JSON, and under what licence?

### Takeaway
Use the llama.cpp `llama-server` that is already installed. Its OpenAI-compatible `/v1/chat/completions` accepts `response_format` with a JSON schema, which it compiles to a GBNF grammar, so the decoder cannot produce output outside the schema. You don't need Ollama, which also supports JSON-schema `format` and now has an MLX backend. It would only add another install for little gain at 3–5 GB model sizes.

### Cited Findings
- llama-server turns a JSON schema into a grammar for each request. For `/chat/completions`, put the schema in `response_format` as either `{"type":"json_object","schema":...}` or `{"type":"json_schema","json_schema":{"schema":...}}` — [llama.cpp grammars README](https://raw.githubusercontent.com/ggml-org/llama.cpp/HEAD/grammars/README.md)
- Important caveat: the schema only constrains decoding and is not added to the prompt ("The model has no visibility into the schema"), so the prompt must still describe the fields and their meaning. Tool calling is the exception, because there the schemas are injected — [grammars README](https://raw.githubusercontent.com/ggml-org/llama.cpp/HEAD/grammars/README.md)
- Supported schema features: objects with `properties`/`required`/`additionalProperties` (defaults to false), arrays with `items`/`minItems`/`maxItems`, string `minLength`/`maxLength`, integer min/max (not `number`), anchored `pattern`, and `enum`/const [enum is unverified but standard]. Broken or unsupported: mixing `properties` with `anyOf`/`oneOf`, `prefixItems`, nested `$ref`, `patternProperties`, `uniqueItems`, `not`, and `if/then/else`. **Unsupported features are skipped silently.** Avoid `x? x? x?` repetition and use `x{0,N}` instead, because the former is very slow — [grammars README](https://raw.githubusercontent.com/ggml-org/llama.cpp/HEAD/grammars/README.md)
- Server CLI options: `--grammar`, `--grammar-file`, `-j/--json-schema`, `-jf/--json-schema-file`. Function calling and tool use work "for ~any model" through Jinja chat templates (`--jinja` is on by default), and there are OpenAI-compatible chat, responses and embeddings routes plus an Anthropic Messages-compatible route — [llama.cpp server README](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md)
- Pitfall: an empty schema `{}` allows any JSON value, so give the root a concrete type. A March 2026 PR added validation for a missing `json_schema.schema`, which had previously fallen back silently to an empty schema. `json_schema` and `response_format` together in one request return a 400 — [llama-crab docs](https://dominguesm.github.io/llama-crab/en/server/structured/); [simplified.guide](https://www.simplified.guide/_export/xhtml/llama-cpp/server-constrain-json-schema); older bug report [#11847](https://github.com/ggml-org/llama.cpp/issues/11847) (Feb 2025, likely fixed)
- Ollama has supported JSON-schema structured outputs (the `format` parameter) since Dec 6, 2024, with Python and JS library support — [Ollama blog (search summary)](https://ollama.com/blog/mlx)
- Ollama's MLX backend for Apple Silicon was announced in preview on 2026-03-30 with v0.19. Ollama's own figures show Qwen3.5-35B-A3B decode going from 58 to 112 tok/s. Reports conflict on whether MLX became the default in v0.30 (May 2026) and on a claimed ≥32 GB RAM requirement for the preview — [Ollama blog](https://ollama.com/blog/mlx-apple-silicon); [9to5mac](https://9to5mac.com/2026/03/31/ollama-adopts-mlx-for-faster-ai-performance-on-apple-silicon-macs/); [dev.to on v0.30](https://dev.to/jovan_chan_9500711396d4e6/ollama-v030-on-apple-silicon-what-the-stable-mlx-release-actually-changed-from-the-preview-25h7); [dev.to claiming 32 GB](https://dev.to/alanwest/ollama-just-got-93-faster-on-mac-heres-how-to-enable-it-3gce)
- LM Studio offers OpenAI-compatible structured output through `response_format` JSON schema — [LM Studio docs](https://lmstudio.ai/docs/developer/openai-compat/structured-output)
- Licences [unverified, background knowledge; the GitHub API returned 403 from this machine]: llama.cpp is MIT, Ollama is MIT, MLX/mlx-lm is MIT (confirmed for mlx-lm 0.32.2 on [PyPI](https://pypi.org/project/mlx-lm/)), and the LM Studio desktop app is proprietary freeware (its SDKs are MIT).

### Inferences
- llama-server is the best fit. It is already installed, MIT-licensed, has constrained decoding built into its OpenAI-compatible API, and the Python side needs only `httpx` or the `openai` client (Apache-2.0 [unverified]) with no GPL dependencies.
- On a 3–5 GB model, MLX's speed advantage matters less than on large MoE models. Queries are short, so the prompt is about 300–800 tokens and the JSON about 60 tokens. Latency will be dominated by prompt processing plus about 1–2 s of decode on any of these runtimes.
- Keep the schema simple: flat object, enums, nullable fields via `"type":["string","null"]` [behaviour of type arrays in the converter unverified, so test it], and no `anyOf` mixed with properties. Because unsupported keywords are skipped silently, validate the result again in Python with Pydantic.
- To choose among 3–5 tools, use a single schema with an `"intent"`/`"tool"` enum field rather than native tool-calling. One grammar-constrained call is more reliable on small models than the multi-turn tool-call protocol.

### Gaps
- No primary source confirmed whether Ollama's structured outputs work on the MLX runner.
- mlx-lm's own constrained-decoding support was not verified (outlines has an MLX integration [unverified]).

## 2. Which small (1–9B) models are best for Bangla/Banglish and JSON, and what licences and sizes do they have?

### Takeaway
The first choice is **Qwen3.5-4B (Apache-2.0, about 2.8 GB at Q4_K_M)**. If quality is short on Bangla or Banglish, step up to **Qwen3.5-9B (about 6 GB at 4-bit)**. Test **Gemma 4 E4B (Apache-2.0)** alongside it because Google models have historically been strong in Indic languages. Bengali-specific models (TituLLMs 1B/3B) are base or continued-pretraining models with weak instruction and JSON ability, so don't use them as the parser.

### Cited Findings
- Qwen3.5 small dense models (0.8B, 2B, 4B, 9B) were released 2026-03-02 under Apache-2.0 with base variants, a 262K context and native multimodality. Approximate 4-bit sizes are 6 GB for 9B, 3 GB for 4B and under 2 GB for 2B and 0.8B. Artificial Analysis rates the 9B and 4B as the strongest in their size classes but reports 80–82% hallucination rates on AA-Omniscience. That matters little here because the task is extraction, not recall — [Artificial Analysis](https://artificialanalysis.ai/articles/qwen3-5-small-models); [HF Qwen3.5-9B](https://huggingface.co/Qwen/Qwen3.5-9B); [VentureBeat](https://venturebeat.com/technology/alibabas-small-open-source-qwen3-5-9b-beats-openais-gpt-oss-120b-and-can-run)
- Qwen3.5 covers 201 languages and dialects (up from 119 in Qwen3) with a 248K-token vocabulary shared across all sizes, including the small ones — [RITS/NYU summary](https://rits.shanghai.nyu.edu/ai/qwen-3-5-small-models-9b-parameters-that-beat-120b/); [Alibaba Cloud blog](https://www.alibabacloud.com/blog/qwen3-5-towards-native-multimodal-agents_602894)
- No Bengali-specific benchmark for the Qwen3.5 small models was found. The published multilingual evaluations (MMLU-ProX over 29 languages, WMT24++ over 55) are for the larger models — [Alibaba Cloud blog](https://www.alibabacloud.com/blog/qwen3-5-towards-native-multimodal-agents_602894)
- A community Qwen3.5-4B Q4_K_M GGUF is about 2.78 GB (2,783,446,784 bytes) — [HF munimentai/Qwen3.5-4B-GGUF (via search)](https://huggingface.co/munimentai/Qwen3.5-4B-GGUF)
- Gemma 4 (released 2026-04-02) is **Apache-2.0**, a first for Gemma, since earlier versions used a restrictive Gemma licence. E2B and E4B activate about 2B and 4B parameters and take text and image input, plus audio on the small ones. Sources disagree on whether a 12B size exists. One HF discussion notes a missing LICENSE file, although the metadata says Apache-2.0 — [Google blog](https://blog.google/innovation-and-ai/technology/developers-tools/gemma-4/); [HF gemma-4-E4B-it](https://huggingface.co/google/gemma-4-E4B-it); [The Decoder](https://the-decoder.com/googles-gemma-4-is-now-available-with-apache-2-0-licensing-for-the-first-time/); [HF discussion #44](https://huggingface.co/google/gemma-4-E4B-it/discussions/44)
- TituLLMs (Hishab; ACL Findings 2025) are pretrained Bangla LLMs in 1B and 3B sizes on Llama 3.2, trained on about 37B tokens. They beat their multilingual base models on Bangla benchmarks, though not always, and have limited world knowledge — [arXiv 2502.11187](https://arxiv.org/abs/2502.11187v1); [HF hishab/titulm-llama-3.2-1b-v1.1](https://huggingface.co/hishab/titulm-llama-3.2-1b-v1.1). The Llama 3.2 Community Licence applies [unverified], which is not OSI.
- LilTii (0.6B Bengali) reportedly beats Qwen2.5-0.5B and Qwen3-0.6B on Bengali benchmarks. It is too small for robust instruction-following JSON — [HF blog](https://huggingface.co/blog/Polygl0t/liltii)
- Speed on M4 (weak data): a user-submitted figure gives 92 tok/s for Qwen3.5-4B Q4_K_M via Ollama on a 16 GB M4 (Feb 2026, looks high). Estimator sites give about 33 tok/s. A measured qwen3.5:9b run on a 24 GB M4 mini reached 27.3 tok/s with Ollama default and about 17 tok/s with a llama.cpp Q4_K_M GGUF — [llmcheck](https://llmcheck.net/models/qwen-35-4b-on-m4/); [willitrunai](https://willitrunai.com/can-run/hf-unsloth--qwen3-5-4b-gguf-on-m4-air-24gb); [computingforgeeks](https://computingforgeeks.com/ollama-lm-studio-mlx-mac/)

### Inferences
- Memory budget on 16 GB: macOS + Postgres + browser take about 6–9 GB, so a 4B model at Q4_K_M (about 2.8 GB plus about 0.5–1 GB KV cache at 4–8K context) is comfortable. A 9B at Q4 (about 6 GB plus KV) is workable but tight with a heavy browser. Run with a small context such as `-c 4096`, because the parser prompt is short.
- Qwen3.5 small models default to "thinking". For the JSON parser, disable it (for example with a chat-template kwarg `enable_thinking=false` [unverified for 3.5]) or the grammar will force JSON immediately anyway. Test both modes, because grammar-constrained output without thinking is fastest.
- Banglish and typos ("resturant", "sofware", "jader website nai") are best handled by pre/post-processing. Normalise area names against a Dhaka area gazetteer (Gulshan, Mirpur 10, Dhanmondi…) and map categories to an enum taken from the DB. A `category` enum in the grammar forces typos onto a valid DB category, which turns fuzzy matching into the model's job. With a large category list, have the model output a free string and then fuzzy-match in Python (for example rapidfuzz, MIT [unverified]).
- The 0.8B and 2B models are worth A/B testing for speed, but Bangla-script understanding at that size is likely poor (no benchmark found).

### Gaps
- No head-to-head Bangla/Banglish evaluation was found for Qwen3.5-4B/9B versus Gemma 4 E4B, and no local benchmark could be run. The user should build a 30–50 query test set, using their own examples, and score exact-match on fields.
- Llama 4 small sizes, Phi-4-mini, SmolLM3 and BanglaLLaMA/Dhee were not researched within the budget. Background view [unverified]: Llama 4 has no ≤9B dense release, and Phi and SmolLM are weak in Bangla.
- No measured llama-server tok/s for an M4 16 GB was found. Run `llama-bench -m <gguf>` locally.

## 3. Which Python libraries give structured output against a local model, with what licences, and which pair best with llama-server?

### Takeaway
Since llama-server already enforces the grammar server-side, the leanest stack is **Pydantic model → `model_json_schema()` → `response_format` via the `openai` client or httpx → `Model.model_validate_json()`**. If a library is wanted, **Instructor (MIT)** or **Pydantic AI (MIT)** both talk to OpenAI-compatible endpoints and add retries on validation errors. Outlines, xgrammar and lm-format-enforcer matter only when running the model in-process.

### Cited Findings
- PyPI licences and versions checked 2026-12-07: outlines 1.3.3 Apache-2.0; instructor 1.18.0 MIT; pydantic-ai 2.79.0 MIT; llama-cpp-python 0.3.38 MIT; xgrammar 0.2.9 Apache-2.0; lm-format-enforcer 0.11.3 MIT; langgraph 1.2.25 MIT; mlx-lm 0.32.2 MIT; guidance 0.3.1 (licence field empty on PyPI, MIT per repo [unverified]) — [PyPI JSON API](https://pypi.org/pypi/instructor/json) (same endpoint per package)
- Instructor validates on the client side and retries on failure. Outlines instead blocks invalid tokens during generation. XGrammar is vLLM's default structured-output backend, and Outlines increasingly uses XGrammar as its backend. LM Format Enforcer is described as an earlier alternative that has been "mostly subsumed". GBNF grammars are "somewhat painful to write and debug" — [nanonets cookbook](https://nanonets.com/cookbooks/structured-llm-outputs/constrained-decoding/libraries/); [premai guide](https://blog.premai.io/llm-structured-output-from-json-mode-to-self-hosted-inference-complete-guide); [boundaryml](https://boundaryml.com/blog/structured-output-from-llms)

### Inferences
- With llama-server, client-side constrained-decoding libraries (Outlines, guidance, lm-format-enforcer) are redundant because the server does token masking. Use them only if switching to in-process llama-cpp-python or mlx-lm.
- The minimal path adds one dependency (`openai` or plain `httpx`) plus Pydantic. That fits a "no GPL/AGPL" policy, and every library listed above is MIT or Apache.
- Instructor in `JSON_SCHEMA`/`MD_JSON` mode against llama-server works [unverified for current versions], but it duplicates what the server does. Its main value would be retries and the ability to swap to a hosted fallback with the same code.

### Gaps
- No primary-source compatibility matrix was retrieved for Instructor and Pydantic AI against llama-server's `response_format` (for example, whether Pydantic AI's "native output" mode emits `json_schema` that llama-server accepts).

## 4. Is a tool-calling agent loop realistic with a 3–8B model, or should a fixed pipeline be used?

### Takeaway
Use a fixed pipeline with exactly **one** grammar-constrained LLM call that outputs `{intent/tool, category, area, near_me, has_website, has_phone, sort, limit}`, followed by deterministic Python that runs the SQL. A multi-step agent loop (smolagents, LangGraph, Pydantic AI agents) with a 4B model adds latency and failure modes without benefit for this narrow task.

### Cited Findings
- llama-server supports function calling "for ~any model" through Jinja templates, so a native tool-calling loop is technically possible — [llama.cpp server README](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md)
- Grammar-constrained schemas are not visible to the model, but tool schemas are injected into the prompt. Native tool calling therefore gives the model more context but less hard enforcement than `response_format` — [grammars README](https://raw.githubusercontent.com/ggml-org/llama.cpp/HEAD/grammars/README.md)
- Framework licences: LangGraph is MIT and Pydantic AI is MIT ([PyPI](https://pypi.org/project/langgraph/)). smolagents is Apache-2.0 [unverified; PyPI licence field empty].

### Inferences
- A "tool choice among 3–5 tools" is a classification, so put it in the same JSON as an enum field (`"tool": "search_leads" | "count_leads" | "export_csv" | "show_lead" | "clarify"`). One constrained call takes about 1–3 s on an M4 with a 4B model. An agent loop with 2–4 round-trips takes 5–15 s and multiplies the chance of a malformed or looping step.
- Put "agentic" behaviour in deterministic code. For example, if 0 results come back, relax filters (drop `has_website`, widen the area to neighbouring areas) and report what was relaxed. For `near_me`, use a stored home location or `ORDER BY` distance with PostGIS or earthdistance.
- Few-shot examples covering Bangla script, Banglish and English typos in the system prompt matter more than framework choice. Keep the system prompt fixed so llama-server's prompt cache (`cache_prompt`, on by default [unverified]) skips re-processing it.

### Gaps
- No benchmark was found quantifying multi-step tool-calling reliability of Qwen3.5-4B or Gemma 4 E4B. Berkeley Function Calling Leaderboard numbers for these models were not retrieved.

## 5. Free hosted fallbacks: limits and catches as of late 2026

### Takeaway
Hosted fallbacks exist but each has a catch. Gemini's free tier uses your prompts for training and human review. OpenRouter's `:free` models are capped at 50 requests/day without a top-up. Cloudflare Workers AI gives 10,000 Neurons/day, which is plenty for this task. Groq's free tier has per-model RPD/TPD caps. Because local llama-server costs nothing, treat these as optional only.

### Cited Findings
- **Gemini API free tier:** Google's terms say free-tier ("unpaid") content is used to "provide, improve, and develop" products and ML, and human reviewers may read it. The paid tier is excluded. Limits are per project, not per key, RPD resets at midnight Pacific, preview models get tighter limits, and limits "are not guaranteed" — [Gemini API Additional Terms](https://ai.google.dev/gemini-api/terms); [AI Studio rate limits page](https://aistudio.google.com/docs/rate-limits) (ai.google.dev/gemini-api/docs/rate-limits now 301-redirects there)
- The current AI Studio rate-limit page, fetched 2026-12-07, shows free-tier rows only for a few models (Gemini 4 Live 65K TPM; Gemini Decision 1 at 200 RPM / 50K TPM / 10K RPD; Gemini Omni Flash "Not supported") and lists no free figures for other models. Per-model limits must be checked in the AI Studio console at aistudio.google.com/rate-limit — [AI Studio rate limits](https://aistudio.google.com/docs/rate-limits). Third-party blogs claiming specific 2026 Gemini free limits or shutdown dates could not be verified — [neuraplus (low quality)](https://neuraplus-ai.github.io/blog/gemini-api-free-tier.html)
- **OpenRouter `:free` models:** 20 requests/minute. 50 requests/day if under 10 credits have ever been purchased, 1,000/day after at least 10 credits (a one-time US$10 purchase, so not zero-cost) — [OpenRouter limits docs](https://openrouter.ai/docs/api/reference/limits). Free-model providers may log or train on prompts, depending on the provider and your privacy settings [unverified].
- **Cloudflare Workers AI:** 10,000 Neurons/day free, reset 00:00 UTC. Once exceeded, requests error on the Free plan (no overage billing). Paid is $0.011 per 1,000 Neurons. Example: llama-3.2-1b costs 2,457 Neurons per M input tokens and 18,252 per M output tokens, so a 1,000-in/500-out request uses about 11.6 Neurons, or roughly 860 requests/day free. llama-3.2-3b costs 4,625/30,475 and llama-3.1-8b-fp8-fast costs 4,119/34,868 per M — [Cloudflare Workers AI pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/)
- **Groq free tier:** per-model RPM/RPD/TPM/TPD caps, and exceeding them returns HTTP 429 with no charge. Exact limits appear in the console. One third-party page (Sept 2026) lists groq/compound at 250 RPD and gpt-oss-120b at 1K RPD — [Groq rate limits docs](https://console.groq.com/docs/rate-limits); [Groq community](https://community.groq.com/t/do-i-get-charged-for-anything-on-the-groq-free-plan/832); [mintlify free-llm-api-resources](https://www.mintlify.com/cheahjs/free-llm-api-resources/providers/free/groq)

### Inferences
- For a parser call of about 800 input and 80 output tokens on an 8B model, Cloudflare costs about 6 Neurons per query, or roughly 1,500 queries/day free. It is the most generous zero-cost fallback found, and it doesn't require a card on the Free plan [card requirement unverified].
- Gemini free is fine for a personal tool if the user accepts Google training on the queries. Queries contain only search phrases, not lead data, but don't send DB rows.
- OpenRouter's free tier is effectively capped at 50/day unless US$10 is spent once, which conflicts with the zero-money constraint.

### Gaps
- Not researched within the tool budget: GitHub Models free limits, Mistral "Experiment" free tier terms, current Groq per-model numbers from the official console, and whether Cloudflare or Groq support JSON-schema-constrained output for the small models. Background view [unverified]: Groq supports `response_format` json_schema on some models, and Mistral's free tier allows training on data.
