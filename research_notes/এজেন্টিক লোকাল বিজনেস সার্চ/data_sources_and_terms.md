# Business/places data sources for an automated agent (Dhaka, Bangladesh) and their terms

Research date: 2026-12-07. Use case: personal, non-commercial, small volume lead tool (Python + PostgreSQL). This is a report of what the terms say, not legal advice.

## Google Places API (New): pricing, free usage, field tiers, storage rules

### Takeaway
Places API (New) is billed per SKU with monthly free caps per SKU (no single blanket credit in the current table). Phone, website, opening hours and rating are all Enterprise-tier fields ($35/1,000 Text Search, 1,000 free calls/month). The only Places data you may store indefinitely is the place ID; lat/lng may be cached for at most 30 days, and other content may only be cached as the Service Specific Terms expressly allow. A permanent lead database built from Places responses (name, phone, website) does not fit these rules.

### Cited Findings
- Current per-SKU free monthly caps and first-tier prices (per 1,000 calls): Text Search Essentials (IDs Only): unlimited, no charge; Text Search Pro: 5,000 free, $32; Text Search Enterprise: 1,000 free, $35; Text Search Enterprise + Atmosphere: 1,000 free, $40; Nearby Search Pro: 5,000 free, $32; Nearby Search Enterprise: 1,000 free, $35; Place Details Essentials: 10,000 free, $5; Place Details Pro: 5,000 free, $17; Place Details Enterprise: 1,000 free, $20; Place Details Essentials (IDs Only): unlimited, free. Page shows no date. — [Google Maps Platform pricing](https://developers.google.com/maps/billing-and-pricing/pricing)
- Field-to-SKU mapping: `nationalPhoneNumber`, `internationalPhoneNumber`, `websiteUri`, `regularOpeningHours`, `rating` are Enterprise in Place Details, Text Search and Nearby Search. `displayName` is Pro everywhere. `formattedAddress`, `location`, `types` are Essentials in Place Details but Pro in Text/Nearby Search. — [Places API data fields](https://developers.google.com/maps/documentation/places/web-service/data-fields)
- Billing follows the highest tier of any field requested in the field mask, so asking for a phone number in a Text Search makes the whole call an Enterprise call. — inferred from the SKU-per-field table above; see same [data fields page](https://developers.google.com/maps/documentation/places/web-service/data-fields)
- Storage: "You can therefore store place ID values indefinitely." Lat/lng may be cached "for up to 30 consecutive calendar days, after which you must delete the cached coordinates." Otherwise: "Cache or store Google Maps Content only as expressly permitted under the Google Maps Platform Service Specific Terms." — [Places API policies](https://developers.google.com/maps/documentation/places/web-service/policies)
- Attribution: Google Maps logo where possible, or text "Google Maps"; "It must always be clear to end users which content is provided by Google Maps." — [Places API policies](https://developers.google.com/maps/documentation/places/web-service/policies)

### Inferences
- A cost-effective, terms-compliant pattern is: use Text Search Essentials (IDs Only, free/unlimited) to find place IDs, store only place IDs permanently, and fetch details (phone/website) at view time, paying for Enterprise Place Details (1,000 free/month) and not keeping those fields long-term. At personal volumes (under 1,000 detail lookups/month) this would likely cost $0, but a billing account is still needed.
- Storing phone/website/name from the API permanently in PostgreSQL goes beyond the stated caching allowance.

### Gaps
- I could not load the full text of the Google Maps Platform Terms of Service or the Service Specific Terms (page too long for the fetch tool), so I could not quote section 3.2.3 (no scraping / no caching / no creating content) or confirm whether any other Places fields have a caching window. Check https://cloud.google.com/maps-platform/terms and https://cloud.google.com/maps-platform/terms/maps-service-terms directly.
- The pricing page shows no date. From background knowledge (not re-verified here), the March 2025 change replaced the old $200 monthly credit with these per-SKU free caps.
- The page does not say whether the free caps apply per billing account or per project.

## Does scraping Google Maps (consumer site) violate Google's terms for personal, non-commercial use? Practical risks

### Takeaway
The consumer Google Maps Additional Terms (last modified 27 Jan 2026) forbid mass downloading, bulk feeds and copying content, and they contain no personal or non-commercial exception. The general Google Terms (effective 30 Jul 2026) forbid automated access that breaks robots.txt-type instructions and forbid bypassing protective measures. A browser bot that collects listings into a database conflicts with this text even at small scale. Separately, the Maps Platform terms that apply to API users also ban scraping (not quoted here; see Gaps).

### Cited Findings
- Google Maps/Earth Additional Terms, Last Modified January 27, 2026. Section 2 prohibits: "mass download or create bulk feeds of the content (or let anyone else do so)"; copying content unless permitted by the permissions page or IP law such as "fair use"; using Google Maps "to create or augment any other mapping-related dataset" for a substitute service; "redistribute or sell any part of Google Maps or create a new product or service based on Google Maps". No explicit personal/non-commercial allowance is given. — [Google Maps/Google Earth Additional Terms](https://www.google.com/help/terms_maps/)
- Google Terms of Service (effective July 30, 2026), "Don't abuse our services": prohibits "using automated means to access content from any of our services in violation of the machine-readable instructions on our web pages" (e.g. robots.txt that disallows crawling), "spamming, hacking, or bypassing our systems or protective measures", and "abuse, harm, interfere with, or disrupt our services or systems". — [Google Terms of Service](https://policies.google.com/terms)

### Inferences
- Practical risks of the current Playwright/browser scraper: CAPTCHAs ("unusual traffic") and temporary IP blocks, possible account restrictions if logged in, and frequent breakage when Google changes page markup. Solving or bypassing CAPTCHAs would also fall under "bypassing... protective measures". These are general, well-known behaviours; I did not find an official Google source that lists rate thresholds.
- "Small volume" does not change the wording; the terms have no volume threshold or personal-use exception. How enforceable this is against an individual is a legal question these notes do not answer.

### Gaps
- Did not check google.com/robots.txt for the /maps paths in this session.
- No primary source found on specific blocking thresholds.

## Overture Maps Places: licence, attribution, cadence, Bangladesh coverage, phone/website

### Takeaway
Overture Places is a free monthly GeoParquet release (90.3M places as of 2026-11-18.0) that may be stored permanently. Most sources are CDLA-Permissive-2.0, Foursquare-derived records are Apache-2.0 (with a Foursquare copyright notice), and AllThePlaces records are CC0. The schema has phones, websites and a confidence score, but I found no published fill rates for Bangladesh.

### Cited Findings
- Licences per source: most Places sources are CDLA Permissive 2.0; Foursquare data is Apache 2.0 (notice "Copyright 2024 Foursquare Labs, Inc. All rights reserved.", NOTICE.txt linked); AllThePlaces is CC0 1.0. Suggested citation: "Overture Maps Foundation, overturemaps.org". Doc page last updated May 15, 2026. — [Overture attribution](https://docs.overturemaps.org/attribution/)
- Places upstream sources: Meta, Microsoft, PinMeTo, Krick, RenderSEO, DAC, BrightQuery, Birdeye, Uberall, OpenTravel Alliance, Foursquare, AllThePlaces. — [Overture attribution](https://docs.overturemaps.org/attribution/)
- Releases are monthly, usually between the 15th and 23rd. Latest: 2026-11-18.0 (schema v2.0.0), Places +2.1% to 90.3M; Oct 2026: 88.4M (Uberall, Birdeye, OpenTravel added); Sep 2026: 81.5M and the deprecated `categories` property removed (breaking; replaced by `taxonomy`/`basic_category`). — [Overture release notes](https://docs.overturemaps.org/blog/tags/releases/)
- The places schema includes phones, websites and a confidence score; the Places guide notes that completeness of phones/websites affects matching quality. April 2026 fixed a confidence-normalisation regression for Meta-sourced places (~10M updated). — [Places guide](https://docs.overturemaps.org/guides/places); [2026-04-15 release notes](https://docs.overturemaps.org/blog/2026/04/15/release-notes/)
- Recent growth (BrightQuery etc.) was concentrated in the US, Western Europe, Germany, Italy, Denmark, Canada; release notes do not mention Bangladesh or South Asia. — [Overture release notes](https://docs.overturemaps.org/blog/tags/releases/)

### Inferences
- The importer must use `taxonomy`/`basic_category`, not `categories`, from Sep 2026 onwards. Existing code that reads `categories` will break.
- Bangladesh coverage is likely dominated by Meta (Facebook pages) records, since recent provider additions target Western markets. This is an inference; measure it by counting Dhaka-bbox rows with non-null phones/websites in the local import.

### Gaps
- No official Bangladesh/Dhaka counts or phone/website fill rates found.

## OpenStreetMap: ODbL obligations, Overpass and Nominatim policies, Bangladesh POI quality

### Takeaway
OSM data may be stored permanently. ODbL attribution and share-alike apply when you "Publicly" use or convey a derivative database or produced work. "Publicly" means to persons other than yourself, so a purely private database would, on the text, not trigger share-alike. Nominatim is limited to 1 req/s with a real User-Agent and discourages bulk use. The main Overpass instance is meant for the OSM community and discourages app use. For Dhaka-wide extraction, download a Geofabrik or HDX extract instead of hammering public APIs. Dhaka POIs often lack phone/website tags.

### Cited Findings
- OSM requires credit ("display our attribution notice") and making clear the data is ODbL; "If you alter or build upon our data, you may distribute the result only under the same license." — [OSM copyright](https://www.openstreetmap.org/copyright)
- ODbL 1.0: "'Publicly' – means to Persons other than You or under Your control by either more than 50% ownership..."; §4.4 share-alike: "Any Derivative Database that You Publicly Use must be only under the terms of..."; §4.2 notices triggered "If You Publicly Convey this Database..."; §4.6 source-offer triggered "If You Publicly Use a Derivative Database or a Produced Work". — [ODbL 1.0 legal code](https://opendatacommons.org/licenses/odbl/1-0/)
- Nominatim policy: "an absolute maximum of 1 request per second"; must "Provide a valid HTTP Referer or User-Agent identifying the application" (not a library default); bulk geocoding "not encouraged", one-off bulk jobs single-threaded, recurring scripts limited to 4 requests/minute; "Results must be cached on your side"; no client-side autocomplete; attribution required. It also has an LLM-specific rule: LLMs may suggest the service only if they prominently link the policy and explain its restrictions. — [Nominatim usage policy](https://operations.osmfoundation.org/policies/nominatim/)
- Overpass main instance (overpass-api.de, FOSSGIS): "for use by the OSM community only", for one-off manual queries and QA scripts; apps using only OSM data are "strongly discouraged"; commercial use "against the usage policy in pretty much all cases". Alternatives: Private.coffee (no rate limit, notify for large projects), VK Maps, NextGIS (API key), Overpass.ch (free 10k req/month, 30/min), others paid. No numeric quota is published on the wiki for the main instance. — [OSM wiki: Overpass API](https://wiki.openstreetmap.org/wiki/Overpass_API)
- Bangladesh OSM community and exports: WikiProject Bangladesh/Dhaka wiki pages exist; HDX publishes a "Bangladesh Points of Interest (OpenStreetMap Export)" (issue date 2017 in catalog record) and other thematic exports (health facilities, financial services 2021). — [WikiProject Bangladesh](https://wiki.openstreetmap.org/wiki/WikiProject_Bangladesh); [BTAA catalog: Bangladesh POI OSM export](https://geo.btaa.org/catalog/a2da23ca-5e0d-4142-a858-26ff55c3cea7)

### Inferences
- For a personal-only database, the ODbL text (via the "Publicly" definition) suggests no share-alike obligation, but sharing exports, CSVs or a public web view with others would trigger it. Keep the OSM source flag per row so OSM-derived rows can be handled separately.
- The cheapest compliant way to get all Dhaka POIs is one download of the Bangladesh .osm.pbf (e.g. from Geofabrik) filtered locally with osmium/pyosmium, instead of many Overpass calls.

### Gaps
- No quantitative study of Dhaka OSM POI completeness or phone/website tag fill rates found. The HDX POI export date in the catalog (2017) may be an old record; HDX exports are usually refreshed, but I did not verify this.

## Foursquare Open Source Places (FSQ OS Places)

### Takeaway
FSQ OS Places is Apache-2.0 and can be stored permanently with the licence/copyright notice kept. Access is now via the Foursquare Places Portal (Iceberg catalog, free account + token), plus Hugging Face/Snowflake. Its Bangladesh records also flow into Overture, so importing both will create duplicates.

### Cited Findings
- Licence: Apache License 2.0, "Copyright 2024 Foursquare Labs, Inc." Delivery is via the Places Portal Iceberg catalog (account + access token; DuckDB/Spark/PyIceberg snippets). The legacy public S3 bucket is no longer the primary route. Hugging Face and Snowflake are also listed, and PMTiles on S3. Page updated 2026-03-31. — [Foursquare docs: access FSQ OS Places](https://docs.foursquare.com/data-products/docs/access-fsq-os-places)
- Fields mentioned on the access page: `fsq_place_id`, `name`, `fsq_category_ids`, `date_closed`, `date_refreshed`; full schema on a separate "Places OS Data Schemas" page. — same source
- Foursquare is one of Overture Places' upstream sources (Apache 2.0 portion). — [Overture attribution](https://docs.overturemaps.org/attribution/)

### Inferences
- From background knowledge (not verified this session), the OS schema has `tel`, `website`, `email` and social handles, but not hours or ratings. Check the schema page before relying on it.
- Filtering out rows with non-null `date_closed` and old `date_refreshed` is the main quality lever.

### Gaps
- Update cadence, global POI count, Bangladesh coverage and contact-field fill rates were not stated on the page fetched.

## Web search APIs for an agent (finding businesses and contact pages)

### Takeaway
Free tiers changed a lot in 2026 and comparison sources disagree, so verify on vendor pages. Google's Custom Search JSON API is closed to new customers and shuts down on 1 Jan 2027, so do not build on it. Rough free allowances: Tavily ~1,000 credits/month; Brave $5 monthly credit (~1,000 queries at $5/1k); SerpApi 250 searches/month; Exa signup/monthly credits (conflicting figures).

### Cited Findings
- Google Custom Search JSON API: closed to new customers, shutdown January 1, 2027; new projects get 403. Google points to Programmable Search Engine (site search) or Vertex AI Search, now renamed Agent Search in Gemini Enterprise Agent Platform (up to 50 domains, site search). Google offers no self-serve full-web search API to new developers. — [Brave: Google API shutdown](https://brave.com/learn/google-api-shutdown/); [Apify blog](https://blog.apify.com/google-custom-search-api-alternative/); [heise](https://heise.de/-11152411)
- Brave Search API: Search plan $5.00 per 1,000 requests, "free $5 in credits every month", 50 req/s; the old 2,000/month free plan reportedly ended Feb 2026 and a card may be required. — [Brave Search API](https://brave.com/search/api); [apiserpent (third-party)](https://apiserpent.com/blog/free-brave-search-api)
- Tavily: ~1,000 API credits/month free, no card; pay-as-you-go ~$0.008/credit. Exa: conflicting free-credit figures ($20 signup + $10/month vs older $10 signup). SerpApi: 250 free searches/month; monthly subscriptions. These are from third-party comparison blogs dated Sep–Nov 2026. — [Firecrawl: best free web search APIs](https://www.firecrawl.dev/blog/best-free-web-search-apis); [Parallel: best free web search API](https://parallel.ai/articles/best-free-web-search-api.md); [dev.to comparison](https://dev.to/build996/tavily-vs-brave-vs-exa-free-search-apis-for-ai-agents-59m1)

### Inferences
- For Dhaka, the useful agent pattern is: candidate list from Overture/OSM/FSQ, then a web-search call per business ("<name> Dhaka phone" / site lookup) and a fetch of the business's own website or Facebook page for contacts. 1,000 free queries/month ≈ 1,000 enrichments.
- SerpApi resells Google results; whether that fits Google's terms is SerpApi's position, not Google's.

### Gaps
- I did not read each vendor's ToS on storing search results permanently (Brave's Search API terms historically limit storing results; not verified this session). Check Brave, Tavily, Exa and SerpApi terms pages before persisting raw results.

## Bangladesh-specific directories and open datasets

### Takeaway
I found no open-licensed, maintained Bangladesh business directory. Usable open sources are OSM exports (HDX, Geofabrik), Overture and FSQ. Other datasets are either research one-offs with unclear licences or commercial.

### Cited Findings
- HDX / BTAA catalog: Bangladesh POI, health facilities, financial services (2021), Cox's Bazar POI OSM exports, public access. — [BTAA catalog: Bangladesh POI](https://geo.btaa.org/catalog/a2da23ca-5e0d-4142-a858-26ff55c3cea7); [Bangladesh Health Facilities export](https://geo.btaa.org/catalog/a9411dc3-bfba-4c81-ae67-1040f2fae430)
- BanglaDine2024 (Mendeley Data): restaurant dataset for major Bangladeshi urban areas; licence and method not verified. — [Mendeley Data](https://data.mendeley.com/datasets/hxrmzggw5b)
- xMap (commercial): claims ~63,645 business-services locations in Bangladesh, 15,545 in Dhaka city; vendor figures, not open data. — [xMap](https://www.xmap.ai/location-intelligence-reports/business-services-locations-in-bangladesh)
- World Bank catalog has Bangladesh spatial / Dhaka transport datasets (not business POIs). — [World Bank data catalog](https://datacatalog1.worldbank.org/search/dataset/0062649/Bangladesh-Spatial-Database)

### Inferences
- Local commercial directories (e.g. Bangladesh yellow-pages style sites) exist but were not reviewed. Their ToS usually forbid scraping, so treat them like Google Maps.

### Gaps
- No government open business registry (e.g. RJSC company register, trade-licence data from Dhaka North/South City Corporations) was confirmed as openly downloadable with addresses/phones in this session.
