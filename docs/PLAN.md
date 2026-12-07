# Lead Generation App: পূর্ণ পরিকল্পনা

**তারিখ:** ২০২৬-১১-২৭ · **অবস্থা:** অনুমোদনের অপেক্ষায় · **প্রজেক্টের নাম:** LeadAtlas (package `leadatlas`, ফোল্ডার `~/Downloads/leadatlas`)

> নিচের কাঠামোর ছবিতে আর কোডের পথে যেখানে `leadapp` লেখা আছে, সেখানে `leadatlas` পড়তে হবে।

এই পরিকল্পনা ১২টা reference প্রজেক্ট গভীরভাবে পর্যালোচনা করে লেখা। পর্যালোচনার বিস্তারিত নোট আছে [research/](research/) ফোল্ডারে:

- [01-gosom-hannesegi.md](research/01-gosom-hannesegi.md)
- [02-scraper-kit-gmapsscraper.md](research/02-scraper-kit-gmapsscraper.md)
- [03-ghostmap-contact-scraper.md](research/03-ghostmap-contact-scraper.md)
- [04-sherlockmaps-osint.md](research/04-sherlockmaps-osint.md)

---

## ০. এক নজরে

**কী বানাচ্ছি:** একটা অ্যাপ যেটা Google Maps থেকে ব্যবসার তথ্য তোলে, ব্যবসার ওয়েবসাইট থেকে ইমেইল, ফোন আর সোশ্যাল লিংক খুঁজে আনে, সেগুলো যাচাই করে, প্রতিটা লিডকে নম্বর দেয়, তারপর ড্যাশবোর্ডে দেখায় আর export বা ইমেইল ক্যাম্পেইন চালাতে দেয়।

**চূড়ান্ত সিদ্ধান্ত (আপনার "সব recommended নাও" অনুযায়ী):**

| বিষয় | সিদ্ধান্ত |
|---|---|
| কোড | সব শূন্য থেকে নিজেদের লেখা। ১২টা repo থেকে শুধু আইডিয়া আর logic, কোনো কোড নয় |
| ব্যবহারকারী | আপনি ও আপনার এজেন্সির টিম (login, সাথে admin/member role) |
| Backend | Python 3.12, FastAPI, Playwright |
| Frontend | Next.js (TypeScript strict), Tailwind, shadcn/ui |
| Database | PostgreSQL |
| OSINT | শুধু কোম্পানি-লেভেল: ফোন যাচাই, ইমেইল ডোমেইন যাচাই, কোম্পানির সোশ্যাল প্রোফাইল। ব্যক্তির তথ্য খোঁজা বাদ |
| Library | Playwright, FastAPI-র মতো সাধারণ open-source library ব্যবহার হবে (GPL লাইসেন্সের library বাদ) |
| কাজের পদ্ধতি | একাধিক agent একসাথে, প্রতিটা module আলাদা agent, আলাদা reviewer agent |

---

## ১. নীতিমালা (যা কখনো ভাঙা হবে না)

1. **Clean-room:** reference repo-র কোড কপি বা port করা হবে না। build agent-রা শুধু `research/` নোট পড়বে, repo-র source নয়।
2. **CAPTCHA বা bot-challenge ভাঙা হবে না।** ব্লক বা CAPTCHA এলে অ্যাপ থামবে, অপেক্ষা করবে আর কারণ জানাবে। (omkarcloud-এর Cloudflare checkbox-এ অটো ক্লিক করার আইডিয়া ইচ্ছা করে বাদ।)
3. **ব্যক্তিগত তথ্য কম রাখা:** রিভিউ লেখকের নাম বা ছবি, মালিকের ব্যক্তিগত তথ্য সেভ হবে না। শুধু ব্যবসার তথ্য।
4. **Anti-spam নিয়ম শুরু থেকেই:** unsubscribe লিংক, suppression তালিকা, দৈনিক সীমা ছাড়া কোনো ক্যাম্পেইন পাঠানো যাবে না।
5. **"Vibe coding" নয়:** প্রতিটা module-এর আগে contract (interface আর data model), সাথে test, type check আর আলাদা review। বিস্তারিত ৭ নম্বর অংশে।

---

## ২. পর্যালোচনা থেকে মূল শিক্ষা

প্রতিটা প্রজেক্ট থেকে কোন আইডিয়া নিচ্ছি, আর তার কোন দুর্বলতা আমরা ঠিক করছি।

| প্রজেক্ট | যে আইডিয়া নিচ্ছি | তার দুর্বলতা, যা আমরা ঠিক করব |
|---|---|---|
| **gosom** | পেজের DOM না পড়ে Google-এর ভেতরের ডেটা (`APP_INITIALIZATION_STATE`) পড়া। Browser ছাড়া fast mode। km-ভিত্তিক grid। Resume। SSRF-নিরাপদ ওয়েবসাইট fetch | ব্লক বা CAPTCHA ধরার কোনো ব্যবস্থা নেই। ডুপ্লিকেট বাদ শুধু এক রানের ভেতরে। Timeout হলেও job "ok" দেখায়। ফলাফল শুধু CSV ফাইলে, database নেই। Fast mode-এ grid চলে না |
| **hannesegi** | কেন্দ্র থেকে দূরত্ব অনুযায়ী সাজানো, ম্যাপে লিড দেখা | দূরত্ব শুধু দেখানোর সময় হিসাব হয়, CSV বা API-তে আসে না |
| **Mahanaicoach kit** | Deep-scan: ভরা grid টুকরাকে ৪ ভাগ করা। শহরের নাম থেকে সীমানা বের করা। MX check। Ad-pixel শনাক্ত। ভুল ওয়েবসাইট ধরার নিয়ম। ব্লক হওয়ার লক্ষণের তালিকা। Headless Chrome-এ রিভিউ সংখ্যা লুকানোর সমস্যা | একবারে একটাই job চলে। ওয়েব ফর্মে শুধু হোমপেজ থেকে ইমেইল খোঁজে |
| **GMapsScraper** | `hl=en` দিয়ে ভাষা স্থির রাখা। একটা ফলাফল খারাপ হলে পুরো কাজ না থামানো। স্থিতিশীল `data-item-id` hook | খুব ধীর (প্রতিটা ব্যবসার জন্য নতুন tab)। Proxy, ডুপ্লিকেট বাদ, grid কিছুই নেই। ইমেইল খোঁজার কোডে বাগ আছে |
| **ghostmap** | Circuit breaker (কারণ অনুযায়ী আলাদা অপেক্ষার সময়)। ইমেইল ফিল্টারের বিস্তারিত নিয়ম। Excel-নিরাপদ CSV। ডেটার অবস্থান বদলালে fallback পথ আর canary যাচাই। Hexagonal grid | README-র দুটো দাবি কোডের সাথে মেলে না। ইমেইলের ranking নেই। দুটো আলাদা export পথ, যাদের কলাম মেলে না |
| **omkarcloud** | লিংক scoring দিয়ে contact পেজ বাছাই। আগে HTTP, দরকারে browser। ১৭টা সোশ্যাল প্ল্যাটফর্ম। "আসল অ্যাকাউন্ট" চিহ্নিত করা। libphonenumber | প্রযুক্তি শনাক্তকরণে GPL library। MX check নেই। `.com` সাইটে দেশ অনুমান ব্যর্থ হয়। `info@`-এর মতো কাজের ইমেইল ফেলে দেয় |
| **SherlockMaps** | ড্যাশবোর্ডের পেজ বিন্যাস। ক্যাম্পেইন, টেমপ্লেট, blacklist। Fixture দিয়ে UI test | সব ডেটা একটা JSON ফাইলে। Login নেই। SMTP পাসওয়ার্ড plain text। `max_results` কাজ করে না। Cancel করলেও browser চলে। Unsubscribe নেই |
| **PhoneInfoga** | ফোন নম্বরের দেশ, ফরম্যাট, লাইনের ধরন | রক্ষণাবেক্ষণ বন্ধ। আমরা `phonenumbers` library দিয়ে অফলাইনে একই কাজ করব |
| **socialscan** | "যাচাই সফল হয়েছে কি না" আর "জিনিসটা আছে কি না" আলাদা রাখা, যাতে rate-limit-কে "নেই" বলে ভুল না হয় | — |
| **maigret** | Self-check: পরিচিত উত্তর দিয়ে নিয়মগুলো নিয়মিত পরীক্ষা করা, ব্যর্থ হলে নিয়ম বন্ধ করা | — |
| **holehe, GHunt** | কিছু না | ব্যক্তি-লেভেলের টুল, তাই পুরোপুরি বাদ |

**পর্যালোচনায় পাওয়া সবচেয়ে গুরুত্বপূর্ণ তথ্য:**

- Fast mode আর detailed mode-এ Google **একই ডেটা কাঠামো** পাঠায়। তাই একটাই parser দুই মোডে কাজ করবে।
- gosom-এর মাপা গতি: fast mode-এ ৫.২ সেকেন্ডে ৫৪টা ব্যবসা, detailed mode-এ ২২.৬ সেকেন্ডে ২৮টা। Fast mode প্রায় ৮ গুণ দ্রুত।
- Google-এর ডেটার ভেতরের অবস্থান বদলায় (২০২৫ আর ২০২৬-এ বদলেছে)। তাই অবস্থানগুলো কোডে ছড়িয়ে না রেখে এক জায়গায় তালিকা হিসেবে রাখতে হবে।
- ghostmap-এর README বলে scroll করার সময় ডেটা ধরা হয়, কিন্তু তার কোডে সেই অংশ সরিয়ে ফেলা হয়েছে। তাই এই বিষয়টা আমাদের নিজেদের পরীক্ষা করে নিশ্চিত হতে হবে (Phase 0)।

---

## ৩. Architecture

```
┌──────────────────────────────────────────────────────────────┐
│  Next.js Dashboard                                            │
│  Search · Jobs · Leads · Map · Campaigns · Settings · Health  │
└───────────────────────────┬──────────────────────────────────┘
                            │ REST (/api/v1) + SSE (live progress)
┌───────────────────────────▼──────────────────────────────────┐
│  FastAPI  (auth · validation · routers, কোনো business logic নয়) │
└───────────────────────────┬──────────────────────────────────┘
                            │
┌───────────────────────────▼──────────────────────────────────┐
│  Application layer: Job Orchestrator                          │
│  search plan → collect → dedup → enrich → verify → score      │
└──┬──────────┬──────────┬──────────┬──────────┬───────────────┘
   │          │          │          │          │
┌──▼───┐ ┌────▼───┐ ┌────▼────┐ ┌───▼────┐ ┌───▼──────┐
│ maps │ │coverage│ │ enrich  │ │scoring │ │ outreach │
│      │ │        │ │ +verify │ │        │ │ + export │
└──┬───┘ └────────┘ └────┬────┘ └────────┘ └──────────┘
   │                     │
┌──▼─────────────────────▼─────────────────────────────────────┐
│  reliability: rate limit · circuit breaker · proxy · canary   │
└──────────────────────────────────────────────────────────────┘
        PostgreSQL (storage)  ·  Task queue (workers)  ·  Docker Compose
```

**স্তরের নিয়ম:** `domain` (খাঁটি logic, কোনো network বা database নয়) → `application` (orchestrator) → `adapters` (maps, enrich, storage, api)। ভেতরের স্তর বাইরের স্তরকে চেনে না। এতে প্রতিটা module আলাদাভাবে test করা যায়, আর আলাদা agent আলাদা module বানাতে পারে।

### Technology stack

| কাজ | পছন্দ | কেন |
|---|---|---|
| ভাষা ও runtime | Python 3.12, `uv` দিয়ে dependency | দ্রুত, lockfile সহ |
| API | FastAPI + Pydantic v2 | স্বয়ংক্রিয় OpenAPI, কড়া validation |
| Browser | Playwright (আসল Chrome channel) | আসল Chrome ব্যবহার করলে user-agent নকল করতে হয় না |
| HTTP | `httpx` (async) | fast mode আর ওয়েবসাইট fetch |
| Database | PostgreSQL + SQLAlchemy 2 + Alembic | আসল database, migration সহ |
| Task queue | Postgres-ভিত্তিক queue (`procrastinate`), `TaskQueue` interface-এর পেছনে | Redis লাগে না। Phase 0-তে যাচাই হবে, না টিকলে Redis-ভিত্তিক বিকল্পে বদল |
| ফোন | `phonenumbers` | অফলাইনে যাচাই আর লাইনের ধরন |
| DNS | `dnspython` | MX check |
| HTML | `selectolax` বা `lxml` | দ্রুত parsing |
| CLI | Typer | Phase 1-এর ইন্টারফেস |
| লগ | `structlog` (JSON) | খোঁজা যায় এমন লগ |
| Frontend | Next.js App Router, TypeScript strict, TanStack Query, Tailwind, shadcn/ui, Leaflet | — |
| API টাইপ | OpenAPI থেকে স্বয়ংক্রিয় TypeScript টাইপ | backend আর frontend-এর টাইপ কখনো আলাদা হবে না |
| মান নিয়ন্ত্রণ | ruff, mypy `--strict`, pytest, ESLint, Vitest, Playwright e2e, GitHub Actions | — |

Library-র সংস্করণ কাজ শুরুর সময়ের সর্বশেষ stable নেওয়া হবে আর lockfile-এ স্থির থাকবে।

---

## ৪. Module অনুযায়ী নকশা

### 🅰️ `maps`: Google Maps থেকে ডেটা সংগ্রহ

| অংশ | কী করবে |
|---|---|
| **Path table** | Google-এর ডেটায় প্রতিটা ফিল্ডের অবস্থান একটা declarative তালিকায়। প্রতি ফিল্ডে একাধিক বিকল্প পথ আর একটা validator (যেমন রেটিং ০ থেকে ৫-এর মধ্যে)। কোন পথ জিতল তার গণনা রাখা হবে, যাতে Google কিছু বদলালে আগেই টের পাই |
| **PlaceParser** | একটাই parser। fast mode, search পেজ আর place পেজ, তিন উৎসের ডেটাই পড়বে |
| **FastCollector** | Browser ছাড়া সরাসরি search request, প্রতি পাতায় ২০টা ফলাফল। সবচেয়ে দ্রুত পথ |
| **BrowserCollector** | Playwright দিয়ে সার্চ খোলা, তালিকা scroll, network response ধরা। Fast mode ব্যর্থ হলে বা বাড়তি ফিল্ড লাগলে |
| **DetailEnricher** | যে লিডে ফোন বা খোলার সময় নেই, শুধু তার জন্য বাড়তি request। সব লিডের জন্য পেজ খোলা হবে না |
| **Consent handler** | Cookie consent পেজ পার হওয়া, অনেক ভাষায় (gosom ৩টা ভাষা জানে, SherlockMaps শুধু জার্মান) |
| **Block signals** | "unusual traffic" পেজ, 429, CAPTCHA, হঠাৎ খালি ফলাফল শনাক্ত করা। "ফলাফল নেই" আর "ব্লক হয়েছি" আলাদা করা |

**তিন মোড:** ⚡ Fast (শুধু FastCollector) · 🔍 Detailed (Browser) · 🎯 **Hybrid (default):** Fast দিয়ে খোঁজা, তারপর শুধু অসম্পূর্ণ লিডে DetailEnricher।

**নিয়ম:** সবসময় `hl=en`। সার্চ URL-এ সরাসরি যাওয়া (পেজের ভেতরে navigate নয়)। একটা লিড ব্যর্থ হলে সেটা বাদ দিয়ে এগোনো। "N/A" জাতীয় লেখা নয়, খালি মান `null`।

### 🅱️ `coverage`: ১২০ লিডের সীমা পার করা

- **Geocoder:** শহরের নাম থেকে সীমানা (OpenStreetMap Nominatim, সেকেন্ডে ১টা request, ফলাফল cache-এ)।
- **Adaptive grid:** এলাকাকে টুকরায় ভাগ। কোনো টুকরায় ফলাফল সীমার কাছে পৌঁছালে সেটা আবার ৪ ভাগ (quadtree), সর্বোচ্চ গভীরতা পর্যন্ত। ঘনবসতি এলাকায় ছোট টুকরা, ফাঁকা এলাকায় বড়।
- **Cell ID:** প্রতিটা টুকরার স্থির ID (query আর স্থানাঙ্কের hash), যাতে resume কাজ করে।
- **Strict clip:** এলাকার বাইরের ফলাফল বাদ (Google zoom-এর ইঙ্গিত পুরোপুরি মানে না)।
- **Distance:** কেন্দ্র থেকে দূরত্ব database-এ সেভ হবে। তাই API, export আর UI সবখানে nearest-first সাজানো যাবে।
- **শুরুর আগে অনুমান:** কতগুলো টুকরা আর আনুমানিক কত সময় লাগবে, ব্যবহারকারীকে আগেই দেখানো।
- Fast mode-এর সাথে grid একসাথে চলবে (gosom-এ এটা চলে না)।

### 🅲 `storage` ও dedup: ডেটা পরিষ্কার রাখা

- **Global dedup:** `place_id`, না থাকলে `cid`, না থাকলে `data_id`, শেষে নাম+ঠিকানা+স্থানাঙ্ক। সব job মিলিয়ে একটা ব্যবসা একবারই থাকবে।
- **Merge নীতি:** নতুন খালি মান কখনো পুরোনো ভালো মানকে মুছবে না। সোশ্যাল লিংক যোগ হবে (set union)।
- **ওয়েবসাইট শ্রেণীবিভাগ:** আসল সাইট, নাকি শুধু Facebook/Instagram পেজ, নাকি সাইটই নেই। ওয়েবসাইট না থাকলেও লিড রাখা হবে (SherlockMaps এগুলো ফেলে দেয়)।
- **ফোন:** দেশ জানা আছে Maps থেকে, তাই সেটা দিয়ে E.164 ফরম্যাট আর লাইনের ধরন (মোবাইল, ল্যান্ডলাইন, VoIP)।

### 🅳 `enrich`: ওয়েবসাইট থেকে contact তথ্য

| অংশ | নিয়ম |
|---|---|
| **Safe fetch** | SSRF সুরক্ষা: hostname resolve করে শুধু public IP-তে যাওয়া, সেই IP-তে সংযোগ স্থির রাখা, redirect-এ আবার যাচাই। Timeout আর সর্বোচ্চ আকারের সীমা |
| **পেজ বাছাই** | হোমপেজ, তারপর লিংক scoring: contact ১০০, impressum ৯০, about/team ৮০, footer-এ থাকলে +২০, nav-এ +১০। তিন মোড: `homepage`, `key_pages` (সর্বোচ্চ ৬ পেজ, default), `deep` (সর্বোচ্চ ২০) |
| **Render escalation** | আগে সাধারণ HTTP। সাইট JavaScript দিয়ে তৈরি হলে headless browser (ছবি, ফন্ট, মিডিয়া বন্ধ রেখে)। Bot wall ধরা পড়লে থামা আর `blocked` চিহ্ন দেওয়া |
| **ইমেইল** | উৎস: mailto, দৃশ্যমান লেখা, JSON-LD, Cloudflare-এ এনকোড করা ইমেইল, `[at]`/`[dot]` রূপ। ফিল্টার: ছবির নাম (`@2x.png`), placeholder, tracker ID, blacklist ডোমেইন (suffix মিলিয়ে, substring নয়)। `info@`-এর মতো role ইমেইল **রাখা হবে** আর `role` চিহ্ন পাবে |
| **ফোন** | `tel:` লিংক আর libphonenumber matcher। তারিখ আর VAT নম্বরকে ফোন ভেবে ভুল না করা |
| **সোশ্যাল** | প্ল্যাটফর্ম অনুযায়ী parser। share/intent/login লিংক বাদ। একটা canonical URL। Wix/Shopify-এর নিজস্ব handle বাদ |
| **Ranking** | প্রতিটা contact-এর confidence নম্বর: কোন পেজে পাওয়া গেছে, footer-এ কি না, ডোমেইন মেলে কি না, handle-এর সাথে নামের মিল। একটা সীমার নিচে হলে "official" বলা হবে না (omkarcloud জোর করে প্রথমটাকে official বলে) |
| **Wrong-website guard** | হোমপেজে লিস্টিং-এর ফোন, নাম বা category-র কোনো শব্দ না থাকলে enrichment বাদ আর `website_mismatch` চিহ্ন |
| **Verify** | MX check (ডোমেইন প্রতি cache), ইমেইল host (Google Workspace, Microsoft 365), free-mail আর disposable চিহ্ন। SMTP দিয়ে inbox পরীক্ষা করা হবে না (অনির্ভরযোগ্য আর IP-র সুনাম নষ্ট করে) |
| **Tech ও pixel** | নিজেদের ছোট নিয়মের তালিকা: CMS (WordPress, Shopify, Wix, Squarespace, Webflow), pixel (Meta, Google Ads, Analytics, Bing, LinkedIn, TikTok), mobile-friendly, SSL। Wappalyzer নয় (GPL) |
| **Result model** | প্রতিটা যাচাইয়ের তিনটা আলাদা উত্তর: যাচাই সফল হয়েছে কি না, মান বৈধ কি না, জিনিসটা আছে কি না। ব্যর্থ যাচাই কখনো "নেই" হিসেবে গোনা হবে না |

Enrichment হবে **ডোমেইন প্রতি একবার** আর cache-এ থাকবে। একই ওয়েবসাইটের ১০টা শাখা থাকলে সাইটটা একবারই crawl হবে।

### 🅴 `scoring`: Lead score (আমাদের নিজস্ব ফিচার)

- প্রতিটা লিডের ০ থেকে ১০০ নম্বর, সাথে ব্যাখ্যা (কোন কারণে কত নম্বর)।
- Weight config থেকে বদলানো যাবে। তৈরি profile: "ওয়েবসাইট দরকার" (সাইট নেই কিন্তু রিভিউ বেশি), "বিজ্ঞাপন চালায়" (pixel আছে), "যোগাযোগযোগ্য" (যাচাই করা ইমেইল আর মোবাইল নম্বর)।
- খাঁটি function, কোনো network নয়। তাই পুরোপুরি test করা যায়।

### 🅵 `reliability`: ব্লক এড়ানো ও স্থিতিশীলতা

- **Rate limiter:** লক্ষ্য প্রতি (Google আর প্রতিটা ওয়েবসাইট ডোমেইন) আলাদা সীমা, সাথে এলোমেলো বিরতি।
- **Circuit breaker:** পরপর ব্যর্থতায় খোলে। অপেক্ষার সময় কারণ অনুযায়ী (CAPTCHA হলে দীর্ঘ, timeout হলে ছোট)। তারপর half-open অবস্থায় পরীক্ষামূলক request। আবার ব্যর্থ হলে অপেক্ষা দ্বিগুণ। অবস্থা database-এ সেভ, যাতে restart-এ না হারায়।
- **Proxy pool:** HTTP/HTTPS/SOCKS5, টুকরা প্রতি round-robin। পাসওয়ার্ড সবখানে `***`। পাসওয়ার্ডসহ SOCKS5 শুরুতেই প্রত্যাখ্যান (Chrome এটা পারে না)।
- **Checkpoint ও resume:** প্রতিটা grid টুকরা শেষ হলে সেভ। Crash বা restart-এর পর আটকে থাকা job নিজে থেকে আবার চালু।
- **সত্যিকারের cancel:** cancel করলে browser আসলেই বন্ধ হবে।
- **সৎ status:** `completed`, `partial` (কারণসহ), `failed`, `cancelled`। Timeout হলে `partial`, কখনো `completed` নয়।
- **Canary self-check:** একটা পরিচিত সার্চ নিয়মিত চালিয়ে দেখা যে parser এখনো সব ফিল্ড পাচ্ছে। ব্যর্থ হলে ড্যাশবোর্ডে সতর্কবার্তা।

### 🅶 `api`, dashboard ও `export`

**API (`/api/v1`):** auth · jobs (তৈরি, তালিকা, বিস্তারিত, cancel, resume, live progress) · leads (filter, sort, পাতা ভাগ, বিস্তারিত) · exports · campaigns · templates · suppression · settings · health। Default-এ localhost-এ bind, CORS সীমিত, গোপন তথ্য (SMTP পাসওয়ার্ড, proxy) encrypt করে সেভ।

**Dashboard-এর পেজ:**

| পেজ | কী থাকবে |
|---|---|
| Dashboard | KPI, চলমান job, সাম্প্রতিক কাজ |
| New Search | ধাপে ধাপে ফর্ম: কী খুঁজবেন, কোথায়, কোন মোড, কোন enrichment। শুরুর আগে সময় ও টুকরার অনুমান |
| Jobs | তালিকা আর বিস্তারিত, live progress (টুকরা, লিড, ধাপ), cancel আর resume |
| Leads | Server-side পাতা ভাগ করা টেবিল। ফিল্টার (ইমেইল আছে, score, রেটিং, ওয়েবসাইট নেই, pixel আছে)। টেবিল আর ম্যাপ দুই ভিউ। একসাথে অনেক লিড export |
| Lead detail | সব ফিল্ড, contact-গুলো উৎস আর confidence সহ, score-এর ব্যাখ্যা |
| Campaigns | তৈরি, প্রাপক preview, পাঠানোর অগ্রগতি, ইতিহাস |
| Templates · Suppression | টেমপ্লেট সম্পাদনা, do-not-contact তালিকা আর import |
| Settings | SMTP, proxy, scoring weight, ব্যবহারকারী |
| Health | Canary ফলাফল, circuit breaker-এর অবস্থা, parser drift |

Component ছোট আর এক কাজের (SherlockMaps-এর ৮০০ লাইনের একটা টেবিল component-এর উল্টো)।

**Export:** একটাই generator থেকে CSV, XLSX, JSON আর webhook। CSV-তে formula injection সুরক্ষা, UTF-8 BOM, ফোনের `+` আর শুরুর `0` অক্ষত। দুই column profile: `compact` আর `full`। Webhook-এ SSRF যাচাই আর HMAC স্বাক্ষর।

### 🅷 `outreach`: ইমেইল ক্যাম্পেইন

- SMTP সেটিং (পাসওয়ার্ড encrypt করা), সংযোগ পরীক্ষা, test mode।
- টেমপ্লেট: sandbox করা template engine, HTML-এ মান নিজে থেকে escape, সাথে plain-text সংস্করণ।
- **বাধ্যতামূলক:** unsubscribe লিংক আর `List-Unsubscribe` header, প্রেরকের ঠিকানাসহ footer, suppression (ইমেইল আর ডোমেইন দুই স্তরে), দৈনিক ও ঘণ্টাপ্রতি সীমা, একই প্রাপককে বারবার না পাঠানোর guard।
- পাঠানোর সময়ও suppression আবার যাচাই (SherlockMaps শুধু শুরুতে একবার দেখে)।
- প্রাপক প্রতি status আর পূর্ণ audit ইতিহাস। Bounce ধরার মৌলিক ব্যবস্থা।

### 🅸 পরে (ঐচ্ছিক)

Chrome extension · AI agent skill (scrape করা লেখা কখনো AI-র context-এ ঢুকবে না, শুধু সংখ্যা আর ফাইলের পথ) · Google Sheets export · সোশ্যাল handle যাচাইয়ের নিয়ম-তালিকা।

---

## ৫. Data model (মূল টেবিল)

| টেবিল | কী রাখে |
|---|---|
| `business` | Maps থেকে পাওয়া ব্যবসা। `place_id` unique। নাম, category, ঠিকানার অংশ, স্থানাঙ্ক, ফোন (E.164 আর ধরন), রেটিং, রিভিউ সংখ্যা, খোলার সময়, ওয়েবসাইট আর তার শ্রেণী |
| `website` | ডোমেইন প্রতি একটা সারি। crawl-এর অবস্থা, tech আর pixel তথ্য, শেষ কবে enrich হয়েছে |
| `contact` | ইমেইল, ফোন বা সোশ্যাল। উৎসের পেজ, confidence, চিহ্ন (role, free-mail, MX ঠিক আছে কি না) |
| `job`, `job_cell` | সার্চের কাজ আর তার grid টুকরা, প্রতিটার অবস্থা ও গণনা |
| `job_result` | কোন job কোন business পেয়েছে, কেন্দ্র থেকে দূরত্বসহ |
| `lead_score` | নম্বর আর ব্যাখ্যা |
| `campaign`, `template`, `send_log`, `suppression` | Outreach |
| `user`, `audit_log`, `breaker_state`, `canary_run` | ব্যবস্থাপনা ও নির্ভরযোগ্যতা |

---

## ৬. গতি ও নির্ভুলতার লক্ষ্য (মাপা যায় এমন)

লক্ষ্যগুলো reference প্রজেক্টের প্রকাশিত মাপ থেকে নেওয়া। এগুলো **লক্ষ্য**, এখনো অর্জিত ফল নয়। Phase 0 আর Phase 1-এ আসল মাপ নেওয়া হবে।

| বিষয় | লক্ষ্য | তুলনা |
|---|---|---|
| Fast mode | ১০ সেকেন্ডের কম সময়ে ৫০টার বেশি ব্যবসা | gosom: ৫.২ সেকেন্ডে ৫৪টা |
| Grid দিয়ে শহর | ৬ মিনিটের কম সময়ে ৪৫০টার বেশি unique ব্যবসা | kit: ৫ মিনিট ২১ সেকেন্ডে ৪৭১টা |
| Enrichment | একসাথে ১৬টা সাইট, ডোমেইন প্রতি একবার | kit: একসাথে ১৬টা |
| ডুপ্লিকেট | একই `place_id` দুবার: শূন্য | — |
| Parser | Fixture সংগ্রহে প্রতিটা ফিল্ড ১০০% সঠিক | — |
| ইমেইলের মান | বের হওয়া ইমেইলের ৯৫%-এর বেশি সঠিক ফরম্যাট আর MX পাস | — |

**গতি আসবে যেখান থেকে:** browser ছাড়া fast mode · শুধু দরকারি লিডে detail request · ডোমেইন প্রতি একবার enrichment · আগে HTTP, দরকারে browser · async concurrency · এক browser-এ অনেক tab।

**নির্ভুলতা আসবে যেখান থেকে:** path table-এ validator · সন্দেহ হলে মান না দেওয়া (ভুল মানের চেয়ে খালি ভালো) · confidence নম্বর · wrong-website guard · MX আর ফোন যাচাই · canary।

---

## ৭. Code-এর মান (vibe coding নয়)

**প্রতিটা কাজ "শেষ" বলার শর্ত (Definition of Done):**

1. আগে contract: interface (`Protocol`) আর Pydantic model লেখা ও অনুমোদিত।
2. `ruff` আর `mypy --strict` পরিষ্কার। কোনো `Any` বা `# type: ignore` কারণ ছাড়া নয়।
3. Unit test আছে। মূল module-এ coverage ৮৫%-এর বেশি।
4. Network-এর সব test অফলাইনে চলে: সেভ করা fixture আর একটা নকল Google সার্ভার দিয়ে। CI কখনো আসল Google-এ যায় না।
5. Function ছোট, এক কাজের। Magic number নয়, নাম দেওয়া config।
6. Public function-এ docstring। Module প্রতি ছোট README।
7. আলাদা reviewer agent পর্যালোচনা করেছে, আর তার পাওয়া সমস্যা ঠিক হয়েছে।
8. ছোট, অর্থপূর্ণ commit। বড় সিদ্ধান্তের জন্য ADR (Architecture Decision Record)।

**Test-এর স্তর:** খাঁটি logic-এর unit test → fixture দিয়ে parser আর extractor test → নকল সার্ভার দিয়ে integration test → UI-র e2e test (API-র উত্তর fixture থেকে) → আসল Google-এ ছোট একটা smoke test (হাতে চালানো, CI-তে নয়)।

**প্রজেক্টের কাঠামো:**

```
leadapp/
├── backend/
│   ├── src/leadapp/
│   │   ├── domain/        models, value objects (খাঁটি)
│   │   ├── maps/          path table, parser, collectors, consent, signals
│   │   ├── coverage/      geocode, grid, quadtree, distance
│   │   ├── enrich/        fetch, crawl policy, extractors, verify, ranking
│   │   ├── scoring/
│   │   ├── reliability/   rate limit, breaker, proxy, canary
│   │   ├── storage/       ORM models, repositories, migrations
│   │   ├── jobs/          orchestrator, queue tasks, checkpoints
│   │   ├── export/        csv, xlsx, json, webhook
│   │   ├── outreach/      smtp, templates, campaigns, suppression
│   │   ├── api/           routers, schemas, auth
│   │   └── cli/
│   └── tests/             unit/, integration/, fixtures/
├── frontend/              Next.js
├── docs/                  PLAN, ARCHITECTURE, ADR, research
├── docker-compose.yml · Makefile · .github/workflows/
```

---

## ৮. Multi-agent কাজের পরিকল্পনা

**মূল নীতি: contract আগে, তারপর parallel।** সবাই একই contract ধরে কাজ করলে আলাদা agent-এর কাজ পরে জোড়া লাগে।

| নিয়ম | বিস্তারিত |
|---|---|
| **মালিকানা** | প্রতিটা agent একটা নির্দিষ্ট ফোল্ডারের মালিক। দুই agent কখনো একই ফাইল ছোঁয় না |
| **আলাদা worktree** | প্রতিটা agent নিজের git worktree আর branch-এ কাজ করে |
| **Brief** | প্রতিটা agent পায়: contract, সংশ্লিষ্ট research নোট, Definition of Done, কী করা নিষেধ |
| **Reviewer** | প্রতিটা module-এর জন্য নতুন context-এর আলাদা reviewer agent। সে লেখকের যুক্তি দেখে না, শুধু কোড আর contract দেখে |
| **Integration** | আমি (lead) merge করি, পুরো test suite চালাই, তারপর পরের wave |

**Phase 1-এর wave:**

| Wave | ধরন | কাজ |
|---|---|---|
| **0** | Lead একা | Repo, tooling, CI, domain model, সব interface, database schema, fixture সংগ্রহ, technical spike |
| **1** | ৬টা agent একসাথে | ① `maps` path table + parser · ② `maps` collectors + consent + signals · ③ `coverage` · ④ `enrich` fetch + crawl policy · ⑤ `enrich` extractors + verify · ⑥ `storage` + dedup/merge |
| **2** | ৪টা agent একসাথে | ⑦ `jobs` orchestrator + checkpoint · ⑧ `reliability` · ⑨ `export` + CLI · ⑩ `scoring` |
| **3** | Reviewer + lead | প্রতিটা module-এর review, নকল সার্ভারে integration test, আসল Google-এ ছোট smoke test, মাপ নেওয়া |

Phase 2 আর 3 একই পদ্ধতিতে: আগে API contract (OpenAPI), তারপর backend router আর frontend পেজগুলো আলাদা agent-এ parallel।

---

## ৯. ধাপ ও ফলাফল

| Phase | কী তৈরি হবে | শেষ হয়েছে বোঝার শর্ত |
|---|---|---|
| **0: Spike ও ভিত্তি** | Repo, CI, contract, fixture। তিনটা প্রশ্নের উত্তর: (১) fast endpoint Python থেকে কাজ করে কি না, (২) scroll-এর সময় কোন network response-এ ডেটা আসে, (৩) headless-এ রিভিউ সংখ্যার সমস্যা আসল Chrome-এ থাকে কি না | তিন প্রশ্নের লিখিত উত্তর (ADR)। CI সবুজ |
| **1: Engine (MVP)** | A + B + C + D-এর মূল অংশ + reliability-র মূল অংশ + CLI + CSV/XLSX | একটা কমান্ডে একটা শহর থেকে ১২০টার বেশি পরিষ্কার, ডুপ্লিকেটহীন লিড, ইমেইল আর ফোনসহ। ৬ নম্বর অংশের লক্ষ্য মাপা হয়েছে |
| **2: অ্যাপ** | API + auth + dashboard + ম্যাপ + scoring + tech/pixel + canary + webhook | Browser থেকে সার্চ শুরু, live progress, ফিল্টার, export। Restart-এর পর job নিজে থেকে চালু হয় |
| **3: Outreach** | ক্যাম্পেইন, টেমপ্লেট, suppression, সীমা, unsubscribe | Test mode-এ পুরো ক্যাম্পেইন চলে। Suppression তালিকার কেউ মেইল পায় না |
| **4: ঐচ্ছিক** | Extension, AI skill, Google Sheets | — |

---

## ১০. ঝুঁকি ও সীমাবদ্ধতা

| ঝুঁকি | প্রভাব | ব্যবস্থা |
|---|---|---|
| Google ডেটার কাঠামো বদলায় | Parser ভেঙে যায় | Path table, fallback পথ, canary, fixture test। তবুও মাঝে মাঝে হাতে ঠিক করতে হবে |
| Fast endpoint একটা অনানুষ্ঠানিক পথ | যেকোনো সময় বন্ধ বা বদলাতে পারে | Browser mode সবসময় বিকল্প হিসেবে থাকবে। Phase 0-তে আগে যাচাই |
| Rate limit ও ব্লক | কাজ থেমে যায় | Rate limiter, breaker, proxy। বড় কাজে proxy ছাড়া ব্লক হওয়ার সম্ভাবনা বেশি |
| Google-এর Terms of Service | Maps scrape করা ToS-এর বিরুদ্ধে | গতি সীমিত রাখা, শুধু ব্যবসার পাবলিক তথ্য। ঝুঁকি ব্যবহারকারীর |
| ইমেইল আইন (GDPR, CAN-SPAM) | আইনি ঝুঁকি | Suppression, unsubscribe, সীমা, audit। আইন মানার দায়িত্ব ব্যবহারকারীর |
| "Bug-free" দাবি | কোনো সফটওয়্যার শতভাগ বাগমুক্ত হয় না | Test, type check, review আর canary দিয়ে বাগ কমানো আর দ্রুত ধরা |
| অনেক ব্যবসার ইমেইল নেই | ইমেইল পাওয়ার হার সাধারণত অর্ধেকের কম | kit-এর মাপে ১০০টার মধ্যে ৪২টায় ইমেইল। ফোন আর সোশ্যাল দিয়ে পূরণ |

---

## ১১. চূড়ান্ত উত্তর (২০২৬-১১-২৭)

| # | প্রশ্ন | সিদ্ধান্ত | পরিকল্পনায় প্রভাব |
|---|---|---|---|
| 1 | প্রজেক্টের নাম আর ফোল্ডার | **LeadAtlas**, `~/Downloads/leadatlas` | Python package `leadatlas`। নামটা প্রকাশ্যে ব্যবহারের আগে অন্য কোনো ব্র্যান্ডের সাথে মেলে কি না দেখে নিতে হবে |
| 2 | টার্গেট বাজার | **দুটোই** (আন্তর্জাতিক আর বাংলাদেশ) | প্রতি সার্চে দেশ বাছাই। ফোনের ফরম্যাট দেশ অনুযায়ী। বাংলাদেশের মতো বাজারে ইমেইল কম পাওয়া যায়, তাই ফোন, মোবাইল/ল্যান্ডলাইন চিহ্ন আর সোশ্যাল লিংক সমান গুরুত্ব পাবে |
| 3 | অ্যাপ কোথায় চলবে | **এখন local PC-তে, web-based** | Browser-এ চলা dashboard। Docker Compose দিয়ে চালু। শুরু থেকেই এমনভাবে বানানো যাতে পরে কোড না বদলে সার্ভারে তোলা যায় (সেটিং environment variable-এ, login শুরু থেকেই) |
| 4 | Proxy | **নেই, proxy ছাড়াই চলবে** | Default গতি রক্ষণশীল, rate limiter আর circuit breaker বাধ্যতামূলক। Proxy-র সুবিধা থাকবে, পরে যোগ করা যাবে |
| 5 | Git/GitHub | **এখন শুধু local git** | GitHub-এ আপনি নিজে পরে তুলবেন। CI workflow ফাইল তৈরি থাকবে, GitHub-এ তুললেই চালু হবে। ততদিন একই পরীক্ষা `make check` দিয়ে local-এ চলবে |
