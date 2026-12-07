# No-LLM (or tiny-model) query parsing for Bangla / English / Banglish local-business search

Scope: free, offline, permissively licensed Python tools to turn requests like "nearest sofware firm in dhaka", "gulshan e resturant jader website nai", "মিরপুর ১০ এ ফার্মেসি" into structured filters {category, area, near_me, has_website, has_phone, sort} for a Python + PostgreSQL 16 tool (~25k Dhaka businesses, pg_trgm already working on Bangla). Policy: no GPL/AGPL Python deps. Licence/version data below was pulled live from the PyPI JSON API, GitHub API and Hugging Face API on 2026-12-07.

## Typo correction / fuzzy matching against a fixed vocabulary (~150 areas, ~200 categories)

### Takeaway
RapidFuzz (MIT, very actively maintained) is the best single fit: with only ~350-2,000 vocabulary strings (canonical names + aliases), brute-force `process.extractOne` over the whole list is effectively instant, handles any Unicode including Bangla, and gives a score you can threshold. SymSpell (symspellpy, MIT) adds value only for word-level correction of free text with a frequency dictionary; pg_trgm is the right fallback for matching against the 25k business names themselves. TheFuzz is now just a thin wrapper and jellyfish is mainly useful for phonetic keys (Latin-only).

### Cited Findings
- RapidFuzz: v3.14.7, licence MIT, last release 2026-12-01 — [PyPI rapidfuzz](https://pypi.org/project/rapidfuzz/); repo [rapidfuzz/RapidFuzz](https://github.com/rapidfuzz/RapidFuzz)
- symspellpy: v6.10.2, MIT, last release 2026-11-07; repo 876 stars, pushed 2026-11-28; describes itself as "Python port of SymSpell: 1 million times faster spelling correction & fuzzy search through Symmetric Delete" — [PyPI symspellpy](https://pypi.org/project/symspellpy/), [GitHub mammothb/symspellpy](https://github.com/mammothb/symspellpy)
- Original SymSpell (C#): MIT, ~3.5k stars, pushed 2026-10-29 — [wolfgarbe/SymSpell](https://github.com/wolfgarbe/SymSpell)
- jellyfish: v1.3.0, MIT, last release 2026-10-16; repo moved to Codeberg — [PyPI jellyfish](https://pypi.org/project/jellyfish/), [codeberg jpt/jellyfish](https://codeberg.org/jpt/jellyfish/)
- TheFuzz: v0.22.1, MIT, last release 2024-01-19 (no release in ~3 years); repo pushed 2025-03 — [PyPI thefuzz](https://pypi.org/project/thefuzz/), [seatgeek/thefuzz](https://github.com/seatgeek/thefuzz)
- bnlp-toolkit ships a SymSpell-based Bangla spell checker with custom dictionaries — [sagorbrur/bnlp README](https://github.com/sagorbrur/bnlp)
- pg_trgm: user has confirmed it works on Bangla in their DB (project context, not externally sourced).
- Vendor guidance distinguishes typo tolerance (character-level errors) from synonym matching (vocabulary differences); both are needed to avoid zero results — [Doofinder: fuzzy search](https://doofinder.com/en/blog/fuzzy-search)
- Algolia calls spell correction "deceptively difficult to execute well" and notes query scoping (mapping query parts to attributes) makes text search look much smarter — [Algolia: Query understanding 101](https://www.algolia.com/de/blog/product/query-understanding-101)

### Inferences
- Recommended pattern: build an alias dictionary per canonical entity (e.g. area `gulshan` ← {"gulshan", "গুলশান", "gulshan-1", "gulshan 1", "গুলশান ১"}; category `restaurant` ← {"restaurant", "resturant"(optional), "restora", "রেস্টুরেন্ট", "রেস্তোরাঁ", "hotel" (BD usage for eatery)}). Then:
  1. exact n-gram lookup (longest match first, 1-4 tokens) via a dict or Aho-Corasick (`pyahocorasick`, BSD-3-Clause, released 2026-04 — [PyPI](https://pypi.org/project/pyahocorasick/); `flashtext` is MIT but unmaintained since 2018 — [PyPI](https://pypi.org/project/flashtext/));
  2. for leftover tokens/n-grams, `rapidfuzz.process.extractOne(span, aliases, scorer=fuzz.WRatio or fuzz.ratio, score_cutoff≈85)`; use stricter cutoff for short tokens (≤4 chars) to avoid "bar"→"bank" style false positives;
  3. if still unmatched, treat as free text and hit pg_trgm `similarity()`/`%` on business names and categories.
- SymSpell is overkill for a 350-entity vocab but useful if you want to correct arbitrary words using a corpus frequency list built from your own 25k business names/categories (create_dictionary from your data). It is fast because of precomputed deletes; memory is trivial at this scale.
- jellyfish phonetic codes (Metaphone/Soundex) only work on Latin; for Banglish romanisation variants ("mirpur"/"mirpoor") they can help as an extra key, but RapidFuzz on aliases usually suffices.
- Run fuzzy matching on a normalised form: lowercase, NFC/NFKC, Bangla digits → ASCII, strip punctuation, collapse whitespace.

### Gaps
- No published benchmark of RapidFuzz vs SymSpell on Bangla specifically; speed claims for this vocabulary size are inference (trivially small), not measured.
- RapidFuzz's default processor is Latin-oriented lowercasing; behaviour on Bangla combining marks (hasanta, nukta variants) should be tested after normalisation.

## Bangla tooling: transliteration, normalisation, spell-checking, digits

### Takeaway
avro.py (MIT OR Apache-2.0, released 2026-11-29) is the clear choice for Banglish→Bangla (and lossy Bangla→Banglish); bnlp-toolkit (MIT) gives tokenisation, stopwords, and a SymSpell spell checker; `bangla` (MIT) or a 10-line mapping handles digits. Beware: csebuetnlp/normalizer is CC BY-NC-SA 4.0 (non-commercial) and the PyPI package literally named `normalizer` is an unrelated LGPL-3.0 SILPA package from 2013 — use bnunicodenormalizer (MIT) or plain `unicodedata` instead.

### Cited Findings
- avro.py: v2026.11.29, licence "MIT OR Apache-2.0", Python ≥3.10; `avro.parse()` Banglish→Bangla, `avro.reverse()` Bangla→Banglish (README warns reverse is lossy), Bijoy↔Unicode conversion, async variants, "remapped words" (e.g. English words that should not be transliterated) still in progress — [PyPI avro.py](https://pypi.org/project/avro.py/), [GitHub hitblast/avro.py](https://github.com/hitblast/avro.py)
- Avro phonetic engine origin (ibus-avro) is MPL-2.0 — [sarim/ibus-avro](https://github.com/sarim/ibus-avro) (relevant only if porting rules directly; avro.py itself is MIT/Apache).
- bnlp-toolkit: v4.4.1 (2026-04-01), MIT, Python 3.8-3.13; features: basic/NLTK/SentencePiece tokenisers, Word2Vec/FastText/GloVe/Doc2Vec embeddings, CRF POS and NER, text cleaning, corpus (letters, punctuation, stopwords), SymSpell-based spell checking with custom dictionaries, FastText language detection (optional extra) — [GitHub sagorbrur/bnlp](https://github.com/sagorbrur/bnlp), [PyPI](https://pypi.org/project/bnlp-toolkit/)
- banglanltk: v0.0.4, MIT, last release 2020-08-04 (stale) — [PyPI banglanltk](https://pypi.org/project/banglanltk/)
- csebuetnlp/normalizer: README states CC BY-NC-SA 4.0, "restricted to non-commercial research purposes only"; install from git only; does NFKC + rule-based replacements, optional URL/emoji/punctuation handling; last push 2024-05 — [GitHub csebuetnlp/normalizer](https://github.com/csebuetnlp/normalizer)
- PyPI `normalizer` = SILPA project, LGPL 3.0, last release 2013 — not the csebuetnlp one — [PyPI normalizer](https://pypi.org/project/normalizer/)
- bnunicodenormalizer: v0.1.7, MIT, last release 2024-05-26 — [GitHub mnansary/bnUnicodeNormalizer](https://github.com/mnansary/bnUnicodeNormalizer)
- `bangla` package: v0.0.6, MIT, released 2026-06-08 (includes Bangla↔English digit conversion utilities) — [PyPI bangla](https://pypi.org/project/bangla/)
- indic-transliteration: v2.3.110, MIT, released 2026-12-06 — scholarly scheme transliteration (ITRANS/IAST etc.) incl. Bengali — [PyPI](https://pypi.org/project/indic-transliteration/)
- Standalone Bangla spell checkers found are research code, not maintained pip packages: BSpell (CNN+BERT, BLP 2023), MahirMahbub's BERT+Levenshtein contextual checker (MIT, FastAPI app, separate model download) — [BSpell arXiv 2208.09709](https://arxiv.org/abs/2208.09709v2); `shobdohash` is a Bengali Soundex implementation — [libraries.io shobdohash](https://libraries.io/pypi/shobdohash)

### Inferences
- Banglish handling: two complementary strategies:
  (a) keep a Banglish alias list per entity ("mirpur", "dhanmondi", "pharmacy"/"farmesi", "dokan"), matched with RapidFuzz in Latin space; and
  (b) run `avro.parse()` on Latin tokens that did not match English/Banglish aliases and fuzzy-match the result against Bangla aliases. Avro is phonetic so "gulshan"→গুলশান works; but it will also transliterate genuine English words ("software"→সফটওয়্যার-ish garbage), so only apply it to unmatched tokens.
- Bangla→Latin: `avro.reverse()` lets you generate a Latin key for each Bangla area/category name automatically at index-build time, giving free Banglish aliases (review by hand; lossy).
- Digits: translate `str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")` before parsing ("মিরপুর ১০" → "মিরপুর 10" → area `mirpur-10`). No library needed.
- Normalisation: `unicodedata.normalize("NFC", s)` plus a small replacement table (ZWJ/ZWNJ removal, য়/য় and ড়/ড় decomposed forms) is sufficient; bnunicodenormalizer (MIT) if you want a ready one. Avoid csebuetnlp/normalizer if the tool may ever become commercial.
- Bangla spell-checking per se is not needed: correcting against your own ~350-entity alias list is a far narrower, easier problem than general spell-check.

### Gaps
- Did not measure avro.py accuracy on real Banglish spellings ("resturant", "farmesi", "jader"); quality on non-standard romanisation is unverified.
- Did not verify the exact function names in the `bangla` package for digit conversion.
- Did not verify the LICENSE file of csebuetnlp/normalizer directly (GitHub API reported no SPDX id; the README's CC BY-NC-SA statement is the evidence).

## Intent / slot extraction without an LLM

### Takeaway
For this schema (6 slots, closed vocabularies) a deterministic rule pipeline — normalise → dictionary/Aho-Corasick + RapidFuzz entity tagging → keyword/regex rules for near_me, has_website, has_phone, negation and sort — will beat any trainable NLU on accuracy and latency, with zero training data. spaCy (MIT) EntityRuler/PhraseMatcher is an optional, well-maintained framework for the same rules. Rasa NLU is heavy and its open-source line is stagnant; snips-nlu is abandoned (last release 2020). GLiNER is Apache-2.0 and CPU-capable but its multilingual models do not list Bengali and are 0.3B params — use only as an experimental fallback.

### Cited Findings
- spaCy: v3.8.18, MIT, released 2026-11-21 — [PyPI spacy](https://pypi.org/project/spacy/) (EntityRuler/PhraseMatcher are core features; spaCy's blank `bn` language provides a tokenizer).
- Rasa: open-source `rasa` v3.6.21 last released 2025-01-14, Apache-2.0; repo pushed 2026-07 — [PyPI rasa](https://pypi.org/project/rasa/), [RasaHQ/rasa](https://github.com/RasaHQ/rasa)
- snips-nlu: v0.20.2, Apache-2.0, last release 2020-01-15, repo last pushed 2023-05 (effectively dead; old pinned deps) — [PyPI snips-nlu](https://pypi.org/project/snips-nlu/), [snipsco/snips-nlu](https://github.com/snipsco/snips-nlu)
- python `duckling` wrapper: v1.8.0, Apache-2.0, last release 2018-04-15 (wraps old JVM Duckling; stale) — [PyPI duckling](https://pypi.org/project/duckling/). (Facebook's Haskell Duckling would need a separate server; Bengali not a known supported locale — unverified.)
- dateparser: v1.5.1, BSD-3-Clause, released 2026-11-17 (dates only; not needed for this schema) — [PyPI dateparser](https://pypi.org/project/dateparser/)
- GLiNER library: v0.2.30, Apache-2.0, released 2026-10-31; repo ~4.3k stars — [PyPI gliner](https://pypi.org/project/gliner/), [urchade/GLiNER](https://github.com/urchade/GLiNER)
- urchade/gliner_multi-v2.1: Apache-2.0, 209M params per its table (card header shows 0.3B F32), "multilingual" but no named languages and no Bengali mention; trained on urchade/pile-mistral-v0.1 — [HF gliner_multi-v2.1](https://huggingface.co/urchade/gliner_multi-v2.1)
- knowledgator/gliner-x-small: Apache-2.0, 0.3B params; supported-language list (20 languages incl. Hindi, Arabic, Chinese) does not include Bengali; CPU speed not stated — [HF gliner-x-small](https://huggingface.co/knowledgator/gliner-x-small)
- bnlp-toolkit has a CRF-based Bangla NER (generic person/location/org tags, not business categories) — [sagorbrur/bnlp](https://github.com/sagorbrur/bnlp)

### Inferences
- Concrete rule set (applied after normalisation; Bangla digits → ASCII; lowercase Latin):
  - near_me / sort=distance: {"nearest", "near me", "nearby", "closest", "kache", "kachakachi", "আশেপাশে", "কাছে", "কাছাকাছি", "সবচেয়ে কাছের"}.
  - has_website: cue words {"website", "web", "site", "wesite"(fuzzy), "ওয়েবসাইট", "সাইট"} + polarity from negation window (next section).
  - has_phone: {"phone", "number", "mobile", "contact", "ফোন", "নম্বর", "নাম্বার"}.
  - area: dictionary/fuzzy hit over area aliases, with number attachment ("mirpur 10", "মিরপুর ১০", "sector 7", "gulshan-2") via regex `(area)\s*[- ]?\s*(\d{1,2})`.
  - Strip Bangla/Banglish postpositions/fillers before matching: "e", "te", "er", "a" (as in "gulshan e"), "এ", "তে", "এর", "-এ", plus stopwords ("in", "the", "dhaka", "jader", "যাদের", "gula", "গুলো").
  - category: dictionary/fuzzy over category aliases; leftover tokens → free-text pg_trgm.
- spaCy is optional: a pure-Python tagger over token n-grams is <200 lines and has no model download; spaCy's PhraseMatcher becomes worthwhile if you want attribute-based patterns (LOWER, fuzzy via `FUZZY` operator in Matcher) and a standard Doc/Span structure.
- GLiNER could act as a last-resort tagger for English queries (labels like "business type", "neighbourhood"), but it adds torch (~hundreds of MB) and 0.3B-param inference; with closed vocabularies there is little to gain.
- A tiny trainable classifier is unnecessary unless you want to learn from logged queries later; if so, fastText-style or sklearn logistic regression on char n-grams (both permissive) is the cheap path (not researched in depth here).

### Gaps
- No measured CPU latency for GLiNER multi models found on the model cards.
- Did not confirm the Rasa company's current open-source roadmap (CALM/Pro direction) beyond the PyPI release date.
- Did not confirm whether spaCy's Matcher `FUZZY` operator handles Bangla well.

## Multilingual embeddings for semantic matching on CPU / Apple Silicon (+ pgvector)

### Takeaway
multilingual-e5-small (MIT, explicitly tags Bengali, small) is the best free CPU option for embedding the ~350 vocabulary entries and short queries; BGE-M3 (MIT, 100+ languages, 1024-dim, 8192 tokens) is stronger but much larger. paraphrase-multilingual-MiniLM-L12-v2 does NOT list Bengali — avoid it. LaBSE (Apache-2.0) supports Bengali but is aimed at bitext/translation matching. pgvector is under the permissive PostgreSQL License. Embeddings are best used as a fallback mapping of unmatched spans → nearest category, not as the primary parser.

### Cited Findings
- intfloat/multilingual-e5-small: licence MIT, `bn` in its language tags, ~10.5M downloads, last modified 2026-04 — [HF multilingual-e5-small](https://huggingface.co/intfloat/multilingual-e5-small)
- BAAI/bge-m3: MIT; 1024-dim; up to 8192 tokens; "more than 100 working languages"; supports dense, sparse and multi-vector retrieval — [HF bge-m3](https://huggingface.co/BAAI/bge-m3)
- sentence-transformers/LaBSE: Apache-2.0, `bn` tag present — [HF LaBSE](https://huggingface.co/sentence-transformers/LaBSE)
- sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2: Apache-2.0, 384-dim, language tags list ~50 languages incl. hi, mr, gu, ur but not bn — [HF model card](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2); paraphrase-multilingual-mpnet-base-v2 likewise Apache-2.0 without a bn tag — [HF](https://huggingface.co/sentence-transformers/paraphrase-multilingual-mpnet-base-v2)
- Alibaba-NLP/gte-multilingual-base: Apache-2.0, `bn` tag, updated 2026-11 — [HF](https://huggingface.co/Alibaba-NLP/gte-multilingual-base)
- google/embeddinggemma-300m: under the Gemma licence (custom, not OSI) — [HF](https://huggingface.co/google/embeddinggemma-300m)
- l3cube-pune/bengali-sentence-similarity-sbert: CC-BY-4.0, Bengali-specific — [HF](https://huggingface.co/l3cube-pune/bengali-sentence-similarity-sbert)
- sentence-transformers library: v6.3.0, Apache-2.0, released 2026-11-11 — [PyPI](https://pypi.org/project/sentence-transformers/)
- pgvector extension: licence text matches the PostgreSQL License (permissive); pgvector-python v0.5.1, MIT — [pgvector LICENSE](https://github.com/pgvector/pgvector/blob/master/LICENSE), [PyPI pgvector](https://pypi.org/project/pgvector/)

### Inferences
- With only ~350 canonical entities × a few aliases, you don't need pgvector for parsing: precompute embeddings once into a NumPy array and do a dot product in memory (<1 ms). pgvector becomes useful only if you embed the 25k business names/descriptions for semantic search.
- e5 models require "query: " / "passage: " prefixes (well-known E5 convention; not re-verified on the card this session — see Gaps).
- Embedding cosine on short, typo'd Banglish strings is unreliable; run fuzzy/dictionary first and only send leftover spans to embeddings, with a high similarity threshold and a "did you mean" confirmation.
- Loading via sentence-transformers pulls PyTorch; for a lighter footprint, ONNX/`fastembed`-style runtimes exist (not researched here).

### Gaps
- Could not fetch the e5-small card body; parameter count (commonly cited ~118M, 384-dim, 512 tokens) and the prefix requirement were not re-verified this session.
- BGE-M3 parameter count not stated on the fetched card (commonly cited ~568M; unverified here).
- No Bengali-specific retrieval benchmark comparison was gathered.

## Negation in Bangla / Banglish ("nai", "nei", "chara", "without", "no")

### Takeaway
No ready-made library handles Bangla/Banglish negation for search filters; the research literature is about sentiment and shows naive polarity flipping can misfire. For this narrow use (negating an attribute cue like "website"/"phone"), a small cue lexicon with a short token window around the attribute word is the practical and reliable approach.

### Cited Findings
- A 2024 Bengali sentiment study found "না" can amplify rather than flip polarity in context, and that traditional rule-based algorithms missed this — [arXiv 2411.19584](https://arxiv.org/html/2411.19584v1)
- Bengali negation is linguistically complex (double and reduplicated negation occur) and little computational work addresses it — [Springer chapter](https://link.springer.com/chapter/10.1007/978-981-99-2609-1_1)
- Generic rule-based negation: flip within a fixed window after the cue; a five-word scope was most effective in one English study — [arXiv 1705.10130](https://arxiv.org/pdf/1705.10130); rule-based approaches give high precision, lower recall — [arXiv 2204.09588](https://arxiv.org/pdf/2204.09588)

### Inferences
- Bangla/Banglish negators are mostly post-positional (attribute then cue: "website nai", "ওয়েবসাইট নেই"), while English ones are pre-positional ("no website", "without website"). So check both sides: cue within ±2 tokens of the attribute word.
- Suggested cue lexicon:
  - negative/absent: en {"no", "without", "missing", "lacking", "dont have", "doesnt have", "not"}; Banglish {"nai", "nei", "nay", "nae", "na", "chara", "chhara", "charai", "bina", "chara"}; Bangla {"নেই", "নাই", "না", "ছাড়া", "বিহীন", "বিনা", "নাই এমন"}.
  - positive/present: {"with", "has", "have", "ache", "ase", "আছে", "সহ", "wala", "ওয়ালা"}.
  - Default (attribute mentioned without cue) → has_X = true.
- "chara" is ambiguous ("without" vs. "except"); in this domain both map to has_X=false or category exclusion — fine.
- Watch for "na" as a common filler/question tag in Banglish ("ache na?"); restrict "na"/"না" to within 1-2 tokens after the attribute word.

### Gaps
- No library or paper found that offers a Banglish negation cue list; the lexicon above is compiled from general language knowledge, not a cited source.

## Real-world query-understanding pipelines built from dictionaries + fuzzy matching + rules

### Takeaway
Industry query understanding is consistently described as: spell-correct → segment → tag/link segments to entities in a controlled vocabulary (taxonomy/knowledge graph) → map entity types to fields as hard (MUST) or soft (SHOULD) filters. Big players now add LLMs/ANN for linking, but the backbone — a controlled vocabulary plus rules — is exactly what a small Dhaka tool can replicate cheaply.

### Cited Findings
- Daniel Tunkelang (LinkedIn search) describes a pipeline of spellcheck, query tagging (name, title, company, school, geo, skill) and query expansion — [Better search through query understanding (slides)](https://www.slideshare.net/slideshow/better-search-through-query-understanding/34679364)
- Tunkelang: entity recognition drives query scoping to improve precision and can relax entities to improve recall — [AI for Query Understanding](https://dtunkelang.medium.com/ai-for-query-understanding-d8c073095fff); query scoping = deciding which part of the catalog/field a query segment targets — [Query Scoping summary](https://frutik.github.io/awesome-search/Articles/Query-Understanding---Query-Scoping)
- Practitioner notes list dictionary lookup for segmentation and synonym/abbreviation handling, with matched entity types restricting the document fields searched — [sanazb/Query-Understanding](https://github.com/sanazb/Query-Understanding)
- Brand entity linking in e-commerce uses exact or fuzzy matching plus an alias dictionary of known surface forms — [arXiv 2502.01555](https://arxiv.org/html/2502.01555v2)
- DoorDash: queries segmented and linked to a knowledge graph (cuisines, dish types, dietary preferences, brands); candidate concepts retrieved first so output stays in a controlled vocabulary; strict attributes (dietary restrictions) enforced as MUST, softer ones (flavours) as SHOULD — via third-party summary [ZenML LLMOps database](https://www.zenml.io/llmops-database/llms-for-enhanced-search-retrieval-and-query-understanding) (secondary source; original DoorDash post not retrieved)
- Uber Eats has a public query-understanding write-up — [Uber blog](https://www.uber.com/gb/en/blog/uber-eats-query-understanding/) (not read in detail)

### Inferences
- Map directly: Dhaka areas + categories = your "knowledge graph"; area/category/has_website/has_phone = MUST filters; near_me = sort; leftover text = SHOULD (pg_trgm rank boost).
- Log every query with its parse; unmatched spans become new aliases (the "dictionary grows from logs" loop that industry systems rely on).

### Gaps
- No primary engineering blog was found describing a fully non-ML local-search parser; the pattern is inferred from the sources above.

---

### Recommended combination (synthesis of the above)
1. Normalise: `unicodedata` NFC, ZWJ/ZWNJ cleanup, Bangla digits→ASCII, lowercase, punctuation strip (stdlib; optional bnunicodenormalizer, MIT).
2. Tokenise and drop fillers/postpositions ("e", "te", "er", "এ", "তে", "dhaka", "jader", "যাদের").
3. Rule cues: near_me/sort, has_website/has_phone with ±2-token negation window (regex + small lexicon).
4. Entity tagging: longest-match dictionary (dict or pyahocorasick, BSD) over area/category alias tables containing English, Bangla and Banglish forms (Banglish keys auto-seeded with `avro.reverse`, then hand-curated) → RapidFuzz (MIT) for unmatched spans with length-aware cutoffs → `avro.parse` (MIT/Apache) on still-unmatched Latin tokens then RapidFuzz against Bangla aliases.
5. Fallbacks: pg_trgm over category/business-name text; optional multilingual-e5-small (MIT) embeddings of the vocabulary held in memory for semantic "nearest category"; pgvector (PostgreSQL License) only if later embedding all 25k businesses.
6. Avoid: csebuetnlp/normalizer (CC BY-NC-SA), PyPI `normalizer` (LGPL), snips-nlu and python-duckling (abandoned), paraphrase-multilingual-MiniLM (no Bengali), embeddinggemma (non-OSI Gemma licence). All recommended pieces are MIT/Apache/BSD/PostgreSQL-licensed — no GPL/AGPL.
