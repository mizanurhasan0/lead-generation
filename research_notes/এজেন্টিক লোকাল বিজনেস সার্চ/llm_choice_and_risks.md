# LLM choice and risks for a personal Dhaka local-business search agent

Research date: 2026-12-07. Scope: a single-user, non-commercial Python agent that turns English, Bangla or mixed Bangla/English requests (often with typos) into structured filters, calls a few tools (Postgres query, Google Maps scrape trigger, Overture import, geocode), and saves results. Volume is roughly 10–300 requests/day on an Apple Silicon Mac. Older items are marked [older].

## Hosted models: Claude 5 family (plus OpenAI and Gemini). Cost, quality and setup

### Takeaway
At this volume a hosted small model costs almost nothing. Claude Haiku 5.5 is $0.10/$0.50 per MTok, which works out to roughly $0.001 per agent request, or about $1–10/month. Sonnet 5.5 is 20x the price, roughly $1–15/request-thousand ($10–200/month depending on caching and volume), and fits as the "hard case" escalation model. The Claude API has no free tier. Gemini has a free tier, but Google may use free-tier data to improve its products.

### Cited Findings
- Claude API list prices per million tokens (input / output): **Haiku 5.5 $0.10 / $0.50** for prompts up to 100k tokens ($0.50 / $2.50 above 100k). **Sonnet 5.5 $2 / $10. Opus 5.5 $4 / $20.** Haiku 4.5 [older] is $1 / $5 and Sonnet 4.6 [older] is $3 / $15. — [Anthropic pricing docs](https://platform.claude.com/docs/en/about-claude/pricing)
- Cache-hit prices: Haiku 5.5 $0.01/MTok (0.1x). Sonnet 5.5 $0.10/MTok and Opus 5.5 $0.20/MTok (0.05x). A 5-minute cache write costs 1.25x base input and pays for itself after one read. A 1-hour write costs 2x. — [Anthropic pricing docs](https://platform.claude.com/docs/en/about-claude/pricing)
- The Batch API gives 50% off (Haiku 5.5 $0.05/$0.25). It is asynchronous, so it suits bulk enrichment, not interactive queries. — [Anthropic pricing docs](https://platform.claude.com/docs/en/about-claude/pricing)
- Tool use adds a hidden system prompt of **286 tokens** on Haiku 5.5, Sonnet 5.5 and Opus 5.5 with tool_choice auto/none, and 406 tokens on Haiku 5.5 with any/tool. Tool schemas, tool_use blocks and tool_result blocks are billed as normal input. — [Anthropic pricing docs](https://platform.claude.com/docs/en/about-claude/pricing)
- Claude 4.7 and later models use a newer tokenizer that "produces approximately 30% more tokens for the same text." — [Anthropic pricing docs](https://platform.claude.com/docs/en/about-claude/pricing)
- "The Claude API has no free tier or self-serve trial." The minimum credit purchase is $5. Max, Ultra and Team plans include monthly API credits: $100, $200 and up to $500 pooled, respectively. — [Anthropic pricing docs](https://platform.claude.com/docs/en/about-claude/pricing); [Claude pricing page](https://claude.com/pricing)
- Pinning US-only inference with `inference_geo: "us"` costs 1.1x. The global default is standard price. — [Anthropic pricing docs](https://platform.claude.com/docs/en/about-claude/pricing)
- Anthropic's own guidance: "Choose Haiku for simple tasks, Sonnet for most production workloads, and Opus for the most complex reasoning." — [Anthropic pricing docs](https://platform.claude.com/docs/en/about-claude/pricing)
- **Gemini (Google AI Studio pricing page):** the free tier is available for Gemini 3.8 Flash, 3.6 Flash, 3.5 Flash-Lite, 3.1 Flash-Lite, 2.5 Flash-Lite [older] and Gemini 4 Hydrogen. Paid rates include 2.5 Flash-Lite $0.10/$0.40, 3.1 Flash-Lite $0.25/$1.50, 3.5 Flash-Lite $0.30/$2.50, and 3.8 Flash $0.75/$3.75 through 2026-12-31, rising to $1.50/$7.50 from 2027-01-01. The page marks free-tier data as used to improve Google products. — [Google AI Studio pricing](https://aistudio.google.com/docs/pricing)
- Google describes the Gemini free tier as lower-rate-limit and meant for testing. Preview models have tighter limits. — [Gemini pricing (search snippet)](https://ai.google.dev/gemini-api/docs/pricing)
- **OpenAI:** sources conflict. Snapshots of the official pricing page list gpt-5.4-nano at $0.20/$1.25 and gpt-5.4-mini at $0.75/$4.50, while other snapshots show half those figures. Third-party guides list newer "gpt-6-luna" at $0.10/$0.50, but their lineups disagree. One guide says GPT-5 mini/nano [older] are deprecated around 2026-12-11. — [OpenAI pricing](https://developers.openai.com/api/docs/pricing); [morphllm guide](https://morphllm.com/openai-api-pricing) (unverified, third party)

### Inferences
- **Per-request estimate (my assumptions, not sourced):** an agent turn here is about 2–3 model calls. Assume ~1.5–2k tokens of system prompt plus tool schemas (including the 286-token tool prompt), a short query, one or two tool results of ~1k tokens, and ~400–700 output tokens. That totals roughly 8k input and 600 output tokens per request.
  - Haiku 5.5: 8k × $0.10/M + 600 × $0.50/M ≈ **$0.0011/request**. At 30/day (~900/month) that is about **$1/month**. At 300/day (~9,000/month) it is about **$10/month**. Caching the system prompt and tools cuts the input part by up to ~90%.
  - Sonnet 5.5: ≈ $0.016 input + $0.006 output ≈ **$0.022/request** uncached, about $0.011 with caching. That is roughly **$10–20/month at 30/day** and **$100–200/month at 300/day**.
  - Opus 5.5: about 2x Sonnet, roughly $0.04/request. That is overkill for filter extraction.
  - Bangla script usually tokenizes into more tokens per word than English. Combined with the newer tokenizer's ~30% uplift, add a 1.5–2x safety margin to the input estimates. The size of the Bangla effect is not measured in any source here; measure it with the token-counting endpoint.
- If you only use hosted models, the sensible default is Haiku 5.5 with strict tool schemas (enums for category and area, numeric radius), escalating to Sonnet 5.5 on validation failure or low confidence. The cost difference makes it reasonable to escalate on any failure rather than tune a threshold.
- The Gemini Flash-Lite free tier could make hosted cost $0. The trade is that queries and returned business data may be used by Google. That matters if saved leads include personal phone numbers or emails.
- Latency: I found no first-party TTFT numbers for Haiku 5.5 in this pass. Typical small-model hosted calls are sub-second to a few seconds per turn, plus Dhaka-to-US/EU network round trips. Measure before relying on this.

### Gaps
- No official Bangla-specific quality figures for Claude 5.5, Gemini 3.x or GPT models. Vendors publish multilingual averages, and I did not find Bangla breakouts.
- Gemini free-tier RPM/RPD numbers were not retrieved (they are on the rate-limits page).
- Current OpenAI small-model pricing is unresolved because snapshots conflict; check the live page.
- No measured Bangla token inflation ratio for the Claude tokenizer.

## Local models on Apple Silicon (Ollama / LM Studio / llama.cpp / MLX)

### Takeaway
Running locally is feasible and free per request. Ollama has an MLX backend on Apple Silicon (preview since March 2026), and Qwen 3.x and Gemma 4 small models support tool calling. A 16 GB Mac can run 4–9B models, and 24–32 GB comfortably runs ~14–35B quantized models (or MoE models like Qwen3.5-35B-A3B). Evidence for Bangla understanding and Bangla tool-call reliability in these models is thin, mostly vendor claims, so a small local eval set is necessary.

### Cited Findings
- Ollama announced an MLX-powered runtime preview for Apple Silicon on 2026-03-30, which speeds up all Apple Silicon devices. On M5-family chips it uses GPU Neural Accelerators for faster time-to-first-token and generation. — [Ollama blog](https://ollama.com/blog/mlx)
- A secondary report says Qwen3.5-35B-A3B on an M5 with >32 GB went from 58 to 112 tok/s decode with MLX. On a 24 GB M4 Mac mini, Ollama's qwen3.5:9b ran at 27.3 tok/s versus 21.3 tok/s for mlx-lm on the same file, so MLX is not automatically faster. — [Level Up / gitconnected](https://levelup.gitconnected.com/ollama-mlx-nearly-doubles-llm-speed-on-your-mac-58-to-112-tok-s-and-your-old-models-get-none-of-fd1a9ec531fb) (secondary, unverified)
- Blog benchmarks: Qwen3-14B Q4_K_M on M4 Max used ~12.4 GB unified memory at ~28 tok/s, and Qwen3-8B Q4_K_M reached ~112 tok/s on M4 Max. Figures across blogs conflict widely. — [markaicode benchmarks](https://markaicode.com/benchmarks/ollama-qwen-3-m4-max-throughput-benchmark/) (secondary, low confidence)
- Unsloth guidance, as relayed by a blog: don't use 1-bit quants for agentic/tool-calling work. The stated minimum for tool calling is a Q2_K_XL quant (~9.8 GB) for the model discussed. ~32 GB RAM comfortably runs Q4 of a 27B-class model. Agent prompts with tool results quickly exceed a 4K context, so raise `num_ctx`. — [Towards AI](https://pub.towardsai.net/5-ollama-and-mlx-settings-to-optimise-for-a-local-llm-on-a-mac-in-2026-f3d4bbfdfb07) (secondary)
- Qwen 3.5 ships small variants at 0.8B, 2B, 4B and 9B. The 0.8B is described as suited to lightweight assistant tasks, not deep reasoning. — [BentoML overview](https://bentoml.com/blog/the-best-open-source-small-language-models)
- Gemma 4 E2B/E4B are designed for edge use and to support multilingual tasks and function calling (vendor claim). — [AIM roundup](https://analyticsindiamag.com/ai-features/from-alibaba-to-bharatgen-10-small-language-models-that-rivalled-llms-in-2026)
- Google's FunctionGemma (270M) is purpose-built for function calling and uses Gemma's 256k vocabulary to tokenize JSON and multilingual input efficiently. Fine-tuning raised its "Mobile Actions" accuracy from 58% to 85% on an English-oriented eval. — [Google blog: FunctionGemma](https://blog.google/technology/developers/functiongemma/)
- Dhee-Pravega is a 2B-class model on Gemma 4 E2B. Its model card claims accurate in-language function selection across 13 Indian languages including Bengali, and says it is best on short, tool-oriented exchanges and is not a general reasoner. — [Hugging Face model card](https://huggingface.co/dheeyantra/dhee-pravega) (self-reported)
- LilTii, a 0.6B Bengali-from-scratch model, reports beating Qwen2.5-0.5B and Qwen3-0.6B on Bengali benchmarks. This implies the smallest Qwen models are weak in Bengali. — [Hugging Face blog: LilTii](https://huggingface.co/blog/Polygl0t/liltii) (author evaluation)

### Inferences
- Practical shortlist to test in Ollama or LM Studio: Qwen 3.5 9B and Qwen3.5-35B-A3B (MoE, needs ≥32 GB), Gemma 4 E4B or larger Gemma 4, and optionally Dhee-Pravega for a tiny Bangla-aware router. Avoid ≤1B general models for Bangla.
- RAM rule of thumb from the figures above: Q4 weights take about 0.6 GB per billion parameters, plus KV cache. 8–9B fits in 16 GB, 14B in ~16–24 GB, and 27–35B in 32 GB+.
- Speed: 25–110 tok/s is enough for filter JSON of ~100–300 tokens, so about 1–5 s per turn after a cold-load delay. That is competitive with hosted models for this task.
- Reliability: use grammar-constrained or JSON-schema output (Ollama `format` with a JSON schema, llama.cpp GBNF) to fix syntax. Semantic errors such as a wrong area or misread Bangla category are not fixed by constraints. Validate against a gazetteer of Dhaka areas and a category enum.

### Gaps
- No independent benchmark of Bangla or code-mixed tool-calling accuracy for Qwen 3.x, Gemma 4, Llama or Mistral on local quants.
- No authoritative Apple Silicon speed table for the exact candidate models. The figures above are secondary blogs and conflict.
- Did not check the Ollama model library pages for the current "tools" tag list per model.

## Hybrid: local parse, hosted for hard cases

### Takeaway
A hybrid is well supported by the economics. Use a local model (or rules plus fuzzy matching) for the common case and escalate to Haiku 5.5 or Sonnet 5.5 only when schema validation, gazetteer lookup or confidence checks fail. Hosted spend then stays at cents to a few dollars per month, and most queries never leave the machine.

### Cited Findings
- Haiku 5.5 at $0.10/$0.50 and Sonnet 5.5 at $2/$10 per MTok make occasional escalation cheap. — [Anthropic pricing docs](https://platform.claude.com/docs/en/about-claude/pricing)
- Small edge models like Dhee-Pravega self-describe as best at short tool-oriented exchanges, not general reasoning, which supports routing complex cases elsewhere. — [Dhee-Pravega card](https://huggingface.co/dheeyantra/dhee-pravega)

### Inferences
- Suggested escalation triggers: JSON fails schema, an unknown area or category is not in the gazetteer, the user query contains mostly Bangla script with low-confidence parse, or a multi-step plan is needed (scrape, then import, then dedupe).
- A deterministic pre-pass (transliteration plus fuzzy match of "ধানমন্ডি/dhanmondi/dhanmondi 27" against a Dhaka area list) will likely remove most typo and code-mix failures before any LLM is involved.
- For privacy, the hybrid sends only the hard queries externally. Strip saved lead data from escalation prompts and send just the query and schema.

### Gaps
- No published hybrid-routing evaluation for Bangla queries.

## Bangla LLM benchmarks

### Takeaway
Several Bangla benchmarks exist (TituLLMs suite, BnMMLU, BLUCK, BanglaSocialBench, BanglaShield). None I found tests tool or function calling or structured extraction from code-mixed queries. A personal eval set of 50–100 real queries is the only reliable measure for this use.

### Cited Findings
- TituLLMs (ACL Findings 2025) introduced five Bangla benchmark datasets covering world knowledge, commonsense reasoning and reading comprehension, and released models and data. — [arXiv 2502.11187](https://arxiv.org/abs/2502.11187v1)
- BanglaLlama expands the tokenizer and pretrains Bangla models, reporting gains on 7 of 8 tasks. — [arXiv 2410.21200](https://arxiv.org/pdf/2410.21200v2)
- BanglaSocialBench has 1,719 items on sociopragmatic and cultural competence and evaluates 12 LLMs. It cites BnMMLU and BLUCK as other Bangla benchmarks. — [arXiv 2603.15949](https://arxiv.org/pdf/2603.15949)
- BanglaShield is a safety benchmark covering native, romanized and code-mixed Bangla prompts. It is relevant because the user's queries are code-mixed. — [arXiv 2610.24288](https://arxiv.org/pdf/2610.24288)
- The Workshop on Bangla Language Processing (BLP 2025) proceedings host further shared tasks. — [ACL Anthology BLP-2025](https://aclanthology.org/events/banglalp-2025/)

### Inferences
- No benchmark named "BanglaBench" surfaced as a standard reference. Don't cite one without verification.
- Romanized and code-mixed Bangla ("dhanmondi te software company") is a known weak spot worth testing explicitly. BanglaShield's focus on these scripts shows it is a recognized evaluation axis.

### Gaps
- No Bangla function-calling or slot-filling benchmark found.
- Per-model scores for current (late-2026) Claude, Gemini, Qwen and Gemma versions on these benchmarks were not retrieved.

## Risks

### Takeaway
The main technical risks are: the model inventing businesses or phone numbers, prompt injection via scraped page text, runaway tool loops (OWASP LLM01 / LLM06 / LLM10), and stale data. The non-technical risks are that Google's terms forbid automated access regardless of commercial intent, and that Bangladesh's Personal Data Protection Ordinance 2025 (Ordinance No. 61 of 2025) now exists and treats identifying information as protected. Its personal/household exemption could not be confirmed from the news sources I reviewed.

### Cited Findings
- **Prompt injection (OWASP LLM01, ranked #1 in 2025):** attackers can hide text in a document, webpage or knowledge-base entry that the model later reads as context. This applies directly to scraped Maps listings and websites fed to the agent. — [HackerOne on OWASP 2025](https://www.hackerone.com/blog/owasp-top-10-llms-2025-how-genai-risks-are-evolving); [Barracuda](https://blog.barracuda.com/2024/11/20/owasp-top-10-risks-large-language-models-2025-updates)
- **Excessive agency (LLM06):** caused by excessive functionality, permissions or insufficient oversight. The mitigation is minimum necessary tools and permissions. — [HackerOne](https://www.hackerone.com/blog/owasp-top-10-llms-2025-how-genai-risks-are-evolving)
- **Unbounded consumption (LLM10, new in 2025):** failure to restrict resource use causes cost overruns and DoS. A 2026 OWASP edition reportedly reorders rankings, and sources differ on the exact order. — [HackerOne](https://www.hackerone.com/blog/owasp-top-10-llms-2025-how-genai-risks-are-evolving); [CSA on 2026 edition](https://cloudsecurityalliance.org/articles/the-owasp-top-10-for-llm-applications-2026-what-changed-and-why-it-matters)
- **Cost runaway specifics:** search results count as input tokens in later turns. Anthropic recommends `max_content_tokens` to stop large fetched content from consuming excessive tokens. — [Anthropic pricing docs](https://platform.claude.com/docs/en/about-claude/pricing)
- **Google ToS:** the Google Terms of Service (effective 2026-07-30), under "Don't abuse our services", prohibit "using automated means to access content from any of our services" in violation of machine-readable instructions such as robots.txt. The clause makes no commercial/non-commercial distinction. The terms define "consumer" as personal, non-commercial use, but that definition is not tied to the scraping rule. — [Google Terms of Service](https://policies.google.com/terms)
- Google Maps Platform–specific terms (caching or bulk-download limits) could not be retrieved in this pass. — [Maps Platform Terms](https://cloud.google.com/maps-platform/terms) (fetch returned no body)
- **Bangladesh PDPO 2025 exists:** the cabinet approved it on 2025-10-09. The President issued it on 2025-11-06 as **Ordinance No. 61 of 2025**, gazetted with the National Data Governance Ordinance 2025, which creates the National Data Governance Authority (NDGA) as enforcer. — [Digital Policy Alert](https://digitalpolicyalert.org/event/38600-president-implemented-personal-data-protection-ordinance-2025-ordinance-no-61-of-2025); [TBS News](https://www.tbsnews.net/node/1281356); [Dhaka Tribune](https://www.dhakatribune.com/bangladesh/393590/bangladesh-government-approves-personal-data)
- PDPO key points per The Daily Star summary:
  - **Scope:** applies to entities processing personal data in Bangladesh and to foreign entities handling Bangladeshi citizens' data.
  - **Personal data:** "any information that can identify an individual" (names, addresses, location, etc.). Phone and email are not named explicitly in the summary.
  - **Consent:** "informed and explicit consent" is required, withdrawable at any time.
  - **Penalties:** unauthorised collection or use is criminalised, with "up to seven years of imprisonment, a fine of up to BDT 20,00,000, or both."
  - **Cross-border transfer:** only where equivalent protection is guaranteed.
  - **Commencement:** some sections take effect 18 months after gazette notification.
  
  — [The Daily Star](https://www.thedailystar.net/tech-startup/news/bangladeshs-personal-data-protection-ordinance-2025-key-takeaways-4015401)
- Citizens are framed as data owners, with entities acting only as custodians or processors. — [The Daily Star](https://www.thedailystar.net/tech-startup/news/bangladeshs-personal-data-protection-ordinance-2025-key-takeaways-4015401)
- Criticism: TIB called the approval hasty and secretive, and Prothom Alo reports a risk of misuse from unchecked executive powers. A 2026 amendment (Ordinance No. 23 of 2026) is referenced by CCIA, with contents not reviewed. — [Prothom Alo](https://en.prothomalo.com/bangladesh/ikh9acxpg5); [CCIA PDF](https://ccianet.org/wp-content/uploads/2026/04/CCIA-Views-on-Bangladeshs-Personal-Data-Protection-Ordinance.pdf)
- **Hosted API privacy:** Gemini free-tier data is marked as used to improve Google products. Paid tiers have "different data handling." — [Google AI Studio pricing](https://aistudio.google.com/docs/pricing)

### Inferences (not legal advice; my reading of the sources)
- **Hallucinated businesses or phones:** never let the LLM author a business record. It should only emit filters and tool calls. Names, phones and addresses must come from Postgres, Overture or scrape output, with provenance (source, fetched_at). Validate BD phone format (+880 1XXXXXXXXX) but treat format-valid as unverified.
- **Prompt injection:** treat scraped text as data. Don't pass raw HTML or reviews to the planning model, or pass them only in a no-tools extraction call. Enforce a tool allowlist with argument validation. Require confirmation for side-effecting tools (scrape trigger, bulk import, deletes).
- **Cost runaway / loops:** cap tool calls per request (e.g. 5–8), set `max_tokens`, set a monthly spend limit in the Claude Console, and log usage per request. Local models remove dollar cost but can still loop scrapes, which compounds the ToS exposure.
- **Freshness:** Dhaka businesses move or close often. Overture and scraped Maps snapshots go stale, so store `fetched_at` and surface record age. Re-verify phone numbers before outreach.
- **Google ToS:** per the sources, the general Google ToS restriction does not carve out non-commercial use. Personal use does not remove the ToS question. Overture (open data) and the official Places API are the lower-risk routes.
- **PDPO:** because the definition covers "any information that can identify an individual", personal mobile numbers and personal emails of sole proprietors plausibly fall in scope, while purely corporate contacts may not. Whether a personal-use or household exemption exists was not found in the sources reviewed. Note also the cross-border-transfer rule if lead data with personal info is sent to a US-hosted API. Data minimisation (store business-line contacts only, keep it local, delete on request) is the conservative pattern the summaries point toward.

### Gaps
- The PDPO full text was not read. The household exemption, precise commencement dates, the definition of "sensitive data", and whether business contact details of individuals are covered all remain unverified. The 2026 amendment contents are unknown.
- Google Maps Platform Service Specific Terms (caching/scraping) were not retrieved.
- Anthropic's data-retention and training policy for API inputs was not fetched in this pass; check the commercial terms and privacy center.
