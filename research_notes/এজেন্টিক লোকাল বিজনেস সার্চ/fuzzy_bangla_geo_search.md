# Typo-tolerant, Bangla/English mixed, and "nearest" search for a PostgreSQL-backed Dhaka business DB

Scope: personal, local-only Python + PostgreSQL 16 tool, ~25k rows (growing to at most ~500k), fields name/category/address/lat/lng/phone. The dependency policy bans GPL/AGPL **Python packages**. Research done Dec 2026. 15 tool calls; some points below are inference and are marked as such.

## 1. pg_trgm / unaccent / fuzzystrmatch for typos (and their Bangla limits)

### Takeaway
pg_trgm is the right core typo engine at this scale. Use a GIN or GiST trigram index plus `%` / `word_similarity`, ranked by similarity, and it handles "resturant" and "sofware" well. Its behaviour on Bangla script depends on the database's LC_CTYPE: under the C locale, Bangla letters are not treated as alphanumerics, so trigram matching fails. fuzzystrmatch's phonetic functions are ASCII-oriented and add little on top of pg_trgm.

### Cited Findings
- Default thresholds are `pg_trgm.similarity_threshold` = 0.3 (operator `%`), `pg_trgm.word_similarity_threshold` = 0.6 (`<%`, `%>`) and `pg_trgm.strict_word_similarity_threshold` = 0.5 (`<<%`, `%>>`). `set_limit()` is deprecated in favour of `SET pg_trgm.similarity_threshold`. — [PostgreSQL 16 pg_trgm docs](https://www.postgresql.org/docs/16/pgtrgm.html)
- How trigrams are extracted: "pg_trgm ignores non-word characters (non-alphanumerics)", and each word is padded with two leading spaces and one trailing space ('cat' → '  c', ' ca', 'cat', 'at '). Comparisons are case-insensitive in a default build. — [pg_trgm docs](https://www.postgresql.org/docs/16/pgtrgm.html)
- Index support: both `gin_trgm_ops` and `gist_trgm_ops` index `%`, `LIKE`/`ILIKE` (the pattern need not be left-anchored) and regex `~`/`~*`. The KNN distance operator `<->` (1 − similarity) "can be implemented quite efficiently by GiST indexes, but not by GIN indexes". GiST takes a `siglen` parameter (default 12 bytes, range 1–2024); a longer signature gives a more precise search and a bigger index. — [pg_trgm docs](https://www.postgresql.org/docs/16/pgtrgm.html)
- Caveats: a LIKE or regex pattern with no extractable trigrams degenerates into a full index scan. More trigrams in the search string give better selectivity. Inequality is not supported. pg_trgm is a "trusted" extension, so it installs without superuser. — [pg_trgm docs](https://www.postgresql.org/docs/16/pgtrgm.html)
- Devanagari (a script related to Bangla) on a UTF-8 database with the C locale: fuzzy matching failed. The fix offered on pgsql-general was a database CTYPE in which the Indic letters count as alphanumeric (set LC_CTYPE at CREATE DATABASE). — [pgsql-general thread via mail-archive](https://go.mail-archive.com/pgsql-general@lists.postgresql.org/msg48016.html) (the page returned HTTP 522 when fetched; this is taken from the search-result summary only)
- A pgsql-hackers patch discussion proposes collation-aware trigram comparison. This is development work, not released behaviour. — [pgsql-hackers](https://mail-archive.com/pgsql-hackers@lists.postgresql.org/msg227827.html)
- fuzzystrmatch: "soundex, metaphone, dmetaphone, and dmetaphone_alt functions do not work well with multibyte encodings (such as UTF-8). Use daitch_mokotoff or levenshtein with such data." `levenshtein` and `metaphone` accept at most 255 characters of input. Daitch-Mokotoff works best on a single word or name. — [PostgreSQL 16 fuzzystrmatch docs](https://www.postgresql.org/docs/16/fuzzystrmatch.html)

### Inferences
- **Recommended thresholds.** For short business names, use `word_similarity(query, name)` (operator `<%`) rather than whole-string `similarity`. Whole-string similarity penalises a short query against a long name such as "Star Kabab & Restaurant Dhanmondi". Start at about 0.4–0.5 for word similarity and 0.3 for `%` on category or area. Tune on real queries and always ORDER BY score. "resturant" vs "restaurant" shares most trigrams, so it typically passes the 0.3–0.5 range; very short tokens (3–4 characters) have few trigrams and are noisy.
- **Index choice.** At 25k–500k rows either index is fast; queries take milliseconds on a laptop (no benchmark source found; this is an estimate). Use GIN for filtering with `%`/`ILIKE`. Use GiST(siglen=64 or so) if you want `ORDER BY name <-> :q LIMIT 20` KNN. A practical setup is a GIN index on a generated `search_text` column (name + category + area, normalised), plus GiST if you need KNN.
- **unaccent** is irrelevant to Bangla. It is mildly useful for Latin input ("café"). Wrap it in an IMMUTABLE function if you use it in an index expression (a commonly known pattern; not covered in the sources fetched).
- **Locale action item.** Run `SELECT show_trgm('গুলশান ফার্মেসি');` on the actual database. An empty or fragmented result means the database CTYPE does not classify Bangla letters, vowel signs (matras) or virama (hasant) as alphanumerics. Fix it by creating the database with a UTF-8 CTYPE such as `en_US.UTF-8`, or an ICU locale. This is unverified for Bangla vowel signs specifically, which are Unicode combining marks.
- Even when Bangla trigrams work, they only match Bangla against Bangla. "গুলশান" never fuzzy-matches "Gulshan". Cross-script matching needs a transliteration or alias layer (section 3).
- Skip metaphone and dmetaphone: they are English-centric and break on UTF-8. `levenshtein_less_equal(a, b, 2)` is useful as a re-ranker or tie-breaker on short tokens, for example area names, after a trigram prefilter.

### Gaps
- No fetched source confirms whether glibc, macOS libc or ICU CTYPE classify Bengali combining vowel signs as alphanumeric for pg_trgm. This needs an empirical `show_trgm` test.
- No published benchmark of pg_trgm latency at 25k–500k rows was retrieved.

## 2. Full-text search (tsvector) and Bangla

### Takeaway
PostgreSQL has no Bengali stemmer or dictionary. Use the `simple` configuration only, and FTS adds little over pg_trgm for short business names. Keep FTS optional, for exact multi-word matches in addresses.

### Cited Findings
- The `simple` dictionary lowercases each token, drops it if it is in the configured stopword file, and otherwise emits it unchanged as the lexeme. It does no stemming. — [PostgreSQL 16 text search dictionaries](https://www.postgresql.org/docs/16/textsearch-dictionaries.html)
- The Snowball stemmers added in recent cycles include Basque, Catalan and Hindi (2020 Snowball release, targeted at PG13/14) and Armenian, Serbian and Yiddish (integrated Feb 2021, i.e. PG14). Bengali is not among them. — [pgsql-hackers snowball update](https://postgresql.org/message-id/0ecf3651-7392-a042-641b-0b8d24a5fe84%40enterprisedb.com); [commit message](https://www.postgresql.org/message-id/E1lD00E-00060y-JU%40gemulon.postgresql.org)

### Inferences
- The default tsvector parser may split Bangla words at combining marks, depending on locale (unverified). FTS is not a typo solution in any case.
- Recommendation: skip FTS for v1. If you do want it, add `to_tsvector('simple', search_text)` with a GIN index for exact token AND-matching, combined with the trigram score.

### Gaps
- I could not find a maintained Bengali Hunspell or ispell dictionary packaged for PostgreSQL.

## 3. Bangla ↔ English transliteration: libraries, LLM, or alias table

### Takeaway
For Dhaka **place names and category words**, the most reliable approach is a **curated alias table**: about 150 Dhaka areas and sub-areas, and about 100 category synonyms, each with Bangla, English and common Banglish spellings. Fill it once, partly with LLM help, then review by hand. Rule-based transliterators are good for generating extra variants or handling unknown Banglish tokens, but they are not reliable for canonical English place-name spellings.

### Cited Findings
- **avro.py** (hitblast) does Avro Phonetic (Banglish → Bangla) and reverse conversion. The GitHub repo states MIT **or** Apache-2.0 (dual licence). PyPI metadata differs across releases (MIT on some, Apache-2.0 on others). It requires Python ≥3.10 and has active releases through 2025.11. It derives from Kaustav Das Modak's pyAvroPhonetic and was inspired by jsAvroPhonetic. — [GitHub hitblast/avro.py](https://github.com/hitblast/avro.py); [PyPI avro-py 2025.11.2](https://pypi.org/project/avro-py/2025.11.2/)
- **pyAvroPhonetic** (the older original) carries a GNU GPL notice, so the dependency policy excludes it. — [PyPI PyAvroPhonetic](https://pypi.org/project/PyAvroPhonetic/); [GitHub kaustavdm/pyAvroPhonetic](https://www.github.com/kaustavdm/pyAvroPhonetic)
- **indic-transliteration** (the sanscript module) supports a Bengali script scheme and is listed under the MIT licence (libraries.io, v1.2.0). Its schemes are scholarly romanisations (IAST, ITRANS, HK…), not colloquial Banglish. — [libraries.io](https://libraries.io/pypi/indic-transliteration/1.2.0); [PyPI 1.5.2](https://pypi.org/project/indic-transliteration/1.5.2); [GitHub](https://github.com/indic-transliteration/indic_transliteration_py)
- Other candidates turned up in search: `ai4bharat-transliteration` (neural Indic transliteration) and `pybengengphonetic`. I did not verify their licences. — [PyPI ai4bharat-transliteration](https://pypi.org/project/ai4bharat-transliteration); [PyPI pybengengphonetic](https://pypi.python.org/project/pybengengphonetic/1.2.0/)

### Inferences
- **Why not rule-based for places.** Phonetic Bangla→Latin output for "গুলশান" comes out as "gulshan" or "gulshaan" depending on the scheme. For "মোহাম্মদপুর" it gives something like "mohammodpur" while the official spelling is "Mohammadpur". For "ফার্মেসি" it gives "pharmesi"/"farmesi", which is not "pharmacy". A trigram match on the transliterated output partly rescues this, but it is unreliable for categories, which are loanwords. An alias table maps directly and deterministically.
- **avro.py (MIT/Apache) is policy-compliant.** Its useful role is the reverse direction: a user types Banglish ("gulshan", "dhanmondi") and avro.py converts it to Bangla, so a stored Bangla name can be matched by trigram. Pin a version and check its LICENSE file, because the PyPI metadata is inconsistent.
- **Avoid Google Input Tools.** It is an undocumented, unofficial web endpoint with no stable API or terms. Treat it as unsuitable; no official API documentation was found.
- **Suggested alias schema:**
  `alias(term_norm text primary key, kind text check (kind in ('area','category')), canonical text, lat float8 null, lng float8 null)`
  Example rows: ('গুলশান','area','Gulshan'), ('gulshan 1','area','Gulshan-1'), ('ফার্মেসি','category','pharmacy'), ('ঔষধ','category','pharmacy'), ('dawai','category','pharmacy'), ('resturant','category','restaurant').
  - Look up query tokens and bigrams in the table, first exactly and then with pg_trgm on `term_norm`.
  - Normalise before lookup: NFC, lowercase, collapse `[-_/.,]` and spaces, and convert Bangla digits to ASCII (০–৯ → 0–9). After that, "Mirpur-11", "mirpur 11" and "মিরপুর ১১" all reduce to comparable forms.
- **Store Bangla variants on the rows too.** Add a `name_bn` / `aliases` text column, populated offline, so Bangla-script queries can match by trigram without any runtime translation.

### Gaps
- No published accuracy comparison of transliteration libraries on Dhaka place names was found.
- No ready-made open Dhaka area alias dataset was confirmed. OSM `name:bn` / `name:en` tags are a likely seed (inference). Note that OSM data is ODbL-licensed; this licence term was not verified in this session.

## 4. LLM query normaliser vs embeddings / semantic search (pgvector)

### Takeaway
Use the LLM as an **optional query normaliser** that outputs structured filters, for example `{"category":"pharmacy","area":"Gulshan-1","near":true,"text":"..."}`. Validate every LLM output against the alias table. Use deterministic SQL (pg_trgm + alias table) as the always-on fallback. Embeddings (BGE-M3, multilingual-e5) are an optional later add-on. They help with semantic queries ("place to fix my laptop") and cross-script matching, but they are weak on proper-noun typos and exact area filters.

### Cited Findings
- **BGE-M3**: MIT licence, 100+ working languages, 8192-token input, 1024-dimensional dense vectors, and support for dense, sparse and multi-vector retrieval in one model. The model card does not name Bengali specifically. — [Hugging Face BAAI/bge-m3](https://huggingface.co/BAAI/bge-m3)
- Meilisearch's docs note that hybrid search with a multilingual embedding model can give good semantic results regardless of tokenizer support. — [Meilisearch language docs](https://www.meilisearch.com/docs/learn/resources/language)

### Inferences
- **LLM normaliser, pros.** It handles spelling, Bangla, Banglish and intent ("near me", "open now") in one step, and the structured output maps cleanly to SQL WHERE clauses. At 25k rows the LLM never sees the data, only the query, so the cost is one short call per search. Latency is typically a few hundred ms to about 2 s for a hosted API. No pricing or latency figures were fetched in this session, so treat these as rough.
- **LLM normaliser, cons.** It needs a network connection (or a local model), it is non-deterministic, and it can hallucinate area names. Mitigate by constraining the output to an enum built from the alias table (JSON schema or tool call), caching normalised queries, and falling back to pure SQL on timeout.
- **Embeddings, pros.** They give cross-lingual matching with no alias table. With pgvector (an extension inside PostgreSQL; licence not verified this session, believed to be the PostgreSQL licence), 25k × 1024-dim vectors is about 100 MB of float4 data, and an HNSW index is trivial at this size. Exact brute-force search over 25k rows is also fast.
- **Embeddings, cons.** Business names are short proper nouns, and embedding similarity on them is noisy. "Gulshan" and "Banani" embed close together, which is bad for area filtering. A 568M-parameter BGE-M3 is too heavy to run on CPU per query compared with pg_trgm; multilingual-e5-small is lighter (model card not retrieved). Embeddings also need re-embedding whenever rows change.
- **Verdict at this scale:** alias table + pg_trgm first, LLM normaliser second, embeddings only if semantic or "intent" queries turn out to matter.

### Gaps
- The multilingual-e5-small model-card fetch failed, so its licence (widely reported as MIT), dimensions and Bengali coverage were not verified in this session.
- No benchmark of BGE-M3 or e5 retrieval quality on Bangla short-text or place-name tasks was retrieved.
- The pgvector licence and current version were not fetched.

## 5. Dedicated engines: Meilisearch and Typesense

### Takeaway
Both engines have excellent built-in typo tolerance. Neither has dedicated Bengali tokenization; Bangla is space-delimited, so it falls through to the default pipeline. Neither solves Bangla↔English on its own, so you would still need the alias table. At 25k–500k rows on one machine, running and syncing a second server is not worth it when pg_trgm suffices. Meilisearch CE is MIT. Typesense server is reportedly GPL-3.0, which does not break a *Python-package* policy, since you only talk to it over HTTP, but it conflicts with the policy's spirit.

### Cited Findings
- Meilisearch lists optimized tokenization for Latin, German, Swedish, Greek, Cyrillic/Georgian, Armenian, Arabic, Persian, Hebrew, Turkish, Chinese, Japanese, Korean, Thai and Khmer. **Bengali is not listed.** "Languages not listed above still work with Meilisearch", and space-separated languages get the default pipeline. — [Meilisearch language docs](https://www.meilisearch.com/docs/learn/resources/language)
- Meilisearch typo defaults: 1 typo allowed for words of ≥5 characters, 2 typos for ≥9 characters, maximum 2 per word. A typo on the first character counts as two. Typos can be disabled per attribute (`disableOnAttributes`), per word (`disableOnWords`) and on numbers (`disableOnNumbers`). — [Meilisearch typo tolerance settings](https://www.meilisearch.com/docs/learn/relevancy/typo_tolerance_settings)
- Meilisearch licensing: Community Edition remains MIT. From 2025 (v1.28 binaries) an Enterprise Edition is under BUSL-1.1, and its only exclusive feature is sharding. — [Meilisearch blog: Enterprise license](https://www.meilisearch.com/blog/enterprise-license); [v1.28 changelog](https://www.meilisearch.com/docs/changelog/v1.28); [EE docs](https://meilisearch.com/docs/learn/self_hosted/enterprise_edition)
- Typesense: the server is reported as GPL-3.0 and the client libraries as Apache-licensed. Default `num_typos` is reported as 2 (Damerau–Levenshtein). These come from third-party pages, not official docs. — [GitHub typesense/typesense](https://github.com/typesense/typesense); [Railway Typesense guide](https://railway.com/deploy/typesense-fuzzy-search); [Typesense community thread](https://threads.typesense.org/t/29448454/num-typos-is-a-max-typos-that-will-be-tolerated-if-there-are)

### Inferences
- Meilisearch would give a better out-of-the-box "search-as-you-type" experience, with ranking and prefix matching. It is a sensible upgrade path if pg_trgm relevance proves inadequate, but it duplicates data and needs a sync job.
- Meilisearch's character-level typo rules apply to Bangla as Unicode code points. A single Bangla "letter" can be two or three code points (consonant + vowel sign / virama), so typo counting on Bangla is coarser (inference).
- Geo: both engines support geo radius and geo sort natively. That is a convenience, not a necessity.

### Gaps
- The Typesense official licence and typo docs were not fetched directly. Confirm on the GitHub LICENSE file.
- No Bengali-specific relevance evaluation of either engine was found.

## 6. "Nearest" search without PostGIS, geocoding Dhaka areas, and whether PostGIS's GPL matters

### Takeaway
At 25k–500k points, plain SQL haversine with a lat/lng bounding-box prefilter on a B-tree index is fast enough and needs no extension. `cube` + `earthdistance` (contrib, PostgreSQL licence) adds index-assisted radius search. PostGIS's GPL does **not** affect an application that merely connects to it, so for a local personal tool it is a non-issue. Still, the policy covers Python packages, and PostGIS is unnecessary at this scale. For geocoding, use a local gazetteer table (the area aliases with centroid lat/lng) rather than live Nominatim calls.

### Cited Findings
- earthdistance (cube-based): `ll_to_earth(lat, lon)`, `earth_distance(e1, e2)` (metres by default, via `earth()`), and `earth_box(e, radius)`, which returns a cube for indexed `@>` searches. "Some points in this box are further than the specified great circle distance … so a second check using earth_distance should be included." The point-based `<@>` operator returns statute miles with hardwired units and has edge problems at the poles and the ±180° meridian. "The Earth is assumed to be perfectly spherical." Install cube and earthdistance in the same trusted schema. — [PostgreSQL 16 earthdistance docs](https://www.postgresql.org/docs/16/earthdistance.html)
- PostGIS FAQ: software that uses a PostgreSQL/PostGIS database can be "under any license you like". Obligations arise only if you modify and distribute PostGIS itself. — [PostGIS GPL FAQ](https://postgis.net/documentation/faq/gpl-license/); [pgsql-general 2011 thread](https://www.postgresql.org/message-id/4EA694A4.3060005@siriusit.co.uk)
- Nominatim public server policy: at most 1 request per second for the whole application, a custom User-Agent or Referer, caching, no periodic or bulk geocoding beyond small one-off jobs, and violators blocked. The policy does not apply to self-hosted instances. — [OSMF Nominatim Usage Policy](https://operations.osmfoundation.org/policies/nominatim/); [OSM wiki Nominatim](https://wiki.openstreetmap.org/wiki/Nominatim)

### Inferences
- **Option A: plain SQL, zero extensions.** This is the recommended default. Dhaka spans about 0.3° in each direction, so a lat/lng box prefilter is accurate enough.
  ```sql
  CREATE INDEX ON business (lat, lng);
  -- :lat, :lng, :km
  SELECT *, 6371 * 2 * asin(sqrt(
           power(sin(radians(lat - :lat)/2),2) +
           cos(radians(:lat))*cos(radians(lat))*power(sin(radians(lng - :lng)/2),2))) AS km
  FROM business
  WHERE lat BETWEEN :lat - :km/111.0 AND :lat + :km/111.0
    AND lng BETWEEN :lng - :km/(111.0*cos(radians(:lat))) AND :lng + :km/(111.0*cos(radians(:lat)))
  ORDER BY km LIMIT 50;
  ```
  At 25k rows even a full scan computing haversine takes only tens of ms (estimate, not benchmarked).
- **Option B: earthdistance.**
  ```sql
  CREATE EXTENSION cube; CREATE EXTENSION earthdistance;
  CREATE INDEX ON business USING gist (ll_to_earth(lat, lng));
  ... WHERE earth_box(ll_to_earth(:lat,:lng), :m) @> ll_to_earth(lat,lng)
        AND earth_distance(ll_to_earth(:lat,:lng), ll_to_earth(lat,lng)) <= :m
  ORDER BY earth_distance(...)
  ```
  The documentation page does not state that GiST on `ll_to_earth` works for this; it follows from `earth` being a cube domain, so test it with EXPLAIN. Note that `ll_to_earth` must be IMMUTABLE to be indexable. It has been declared so in recent versions, but this is unverified here.
- **Option C: PostGIS.** `geography(Point)` with a GiST index, `ST_DWithin` for radius and `ORDER BY geom <-> point LIMIT k` for true KNN. It is the most capable option and acceptable licence-wise for a local personal tool (FAQ above), but it is a heavy install and unnecessary under 500k points.
- **Exact "k nearest" without a radius:** with Option A, iteratively widen the box (1 km → 3 km → 10 km) until k results appear. With Option B, do the same using earth_box.
- **Geocoding "near Gulshan 1":** resolve the area via the alias table to a stored centroid, then run the radius query. Seed centroids once, either from Nominatim (about 150 area names at ≤1 req/s with caching is a small one-off job within policy) or from OSM place nodes. Hand-correct the result and store it locally. Never geocode per search.
- **Ranking blend (suggested):** `score = 0.6*text_sim + 0.4*exp(-km/2)`, or filter by area/radius first and rank by text similarity.

### Gaps
- No benchmark of earthdistance GiST vs B-tree box vs PostGIS at 25k–500k rows was retrieved.
- No official, openly licensed Dhaka area boundary/centroid dataset was confirmed; candidates include OSM and HDX admin boundaries (unverified).

---
**Recommended concrete stack (summary for the report writer, derived from the findings above):**
1. The PostgreSQL 16 database uses a UTF-8 CTYPE locale (verify Bangla with `show_trgm`). Install `pg_trgm` (and optionally `unaccent`).
2. Add a normalised `search_text` generated column with a GIN `gin_trgm_ops` index. Optionally add `name_bn`.
3. Add an `alias` table (area and category, Bangla/English/Banglish, plus area centroids) and match against it with exact lookup, then trigram lookup.
4. Python normalisation: NFC, lowercase, punctuation/space collapse, Bangla digits → ASCII. Optionally use avro.py (MIT/Apache) to convert Banglish to Bangla.
5. Query flow: normalise → alias lookup (pulls out area and category filters) → leftover text matched with `word_similarity` against `search_text` → optional geo radius/sort with the plain-SQL haversine and box prefilter.
6. Optional: an LLM normaliser with enum-constrained structured output and a cached SQL fallback. Defer pgvector with BGE-M3/e5 and Meilisearch (MIT CE) unless relevance proves inadequate. Avoid Typesense (GPL-3 server) and pyAvroPhonetic (GPL) under the policy.
