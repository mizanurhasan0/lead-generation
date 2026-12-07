# Dependencies

Permitted licences: MIT, BSD, Apache-2.0, ISC, PSF, MPL-2.0 (docs/spec/11-quality.md section 3), plus MIT-0 by lead decision I-5 (docs/spec/_reviews/decisions-phase1.md).
Versions are pinned in `uv.lock`: 71 packages, 43 at runtime and 28 for development.
The licence column quotes the `License-Expression` or `License` field of each installed package's
METADATA, or its licence classifier where those fields are empty. Transitive packages are pulled
in by the packages named in "Needed by".

## Runtime

Direct dependencies (`[project] dependencies` in `backend/pyproject.toml`).

| Package | Licence | Purpose |
|---|---|---|
| pydantic | MIT | Domain models, validation, serialization |
| pydantic-settings | MIT | `Settings` from `LEADATLAS_*` environment variables |
| structlog | MIT or Apache-2.0 (dual) | Structured logging |
| httpx | BSD-3-Clause | Async HTTP client: Nominatim geocoder (coverage), fast Maps search transport (maps), site fetch (enrich) |
| sqlalchemy | MIT | SQL toolkit and async engine (`sqlalchemy[asyncio]`): storage tables and repositories, jobs queue and signals |
| asyncpg | Apache-2.0 | PostgreSQL driver behind the async engine; a dedicated connection for `LISTEN` (jobs signals) |
| alembic | MIT | Database migrations (`storage/migrate.py`, `storage/migrations/`) |
| cryptography | Apache-2.0 or BSD-3-Clause (dual) | Fernet and HKDF for secrets at rest (`storage/secrets.py`) |
| dnspython | ISC | MX lookups for email verification (`enrich/verify/mx_lookup.py`) |
| phonenumbers | Apache-2.0 | Phone extraction, E.164 formatting and line type (enrich extract, rank, verify) |
| selectolax | MIT | HTML parsing with CSS selectors (`enrich/extract/dom.py`). Bundles the Lexbor engine (Apache-2.0; parts derived from NGINX njs are BSD-2-Clause), verified from the Lexbor licence file and the PyPI description on 2026-11-28 |
| tldextract | BSD-3-Clause | Registrable domain and public suffix (`enrich/fetch/urls.py`, `enrich/extract/suffix.py`). Bundled public-suffix-list snapshot (`tldextract/.tld_set_snapshot`) is MPL-2.0 data: the file opens with the MPL-2.0 header |
| idna | BSD-3-Clause | IDNA (A-label) encoding of hosts and email domains (`enrich/fetch/urls.py`, `enrich/extract/email_filters.py`) |
| playwright | Apache-2.0 | Drives the installed Chrome: website renderer (enrich), Maps browser collector (maps) |
| charset-normalizer | MIT | Charset detection when a fetched page is decoded (`enrich/fetch/decode.py`) |
| typer | MIT | Command-line interface of the `leadatlas` command (cli) |
| openpyxl | MIT | XLSX export writer (`export/writers/xlsx.py`) |

Transitive packages.

| Package | Licence | Needed by | Purpose |
|---|---|---|---|
| annotated-types | MIT | pydantic | Reusable constraint types for `typing.Annotated` |
| annotated-doc | MIT | typer | Inline documentation of parameters through `Annotated` |
| anyio | MIT | httpx | Concurrency and networking layer under httpx's async client |
| certifi | MPL-2.0 | httpx, httpcore, requests | Mozilla CA bundle for TLS certificate verification |
| cffi | MIT-0 (accepted by lead decision I-5) | cryptography (not on PyPy) | Foreign Function Interface for calling C code |
| pycparser | BSD-3-Clause | cffi (not on PyPy) | C parser in Python |
| colorama | BSD (classifier only; PyPI licence field empty) | typer (Windows only) | Coloured terminal output on Windows; locked for `sys_platform == 'win32'` only, not installed on macOS |
| et-xmlfile | MIT | openpyxl | XML file reader and writer used by openpyxl |
| filelock | MIT | tldextract | Platform-independent file lock |
| greenlet | MIT AND PSF-2.0 | playwright; sqlalchemy (`asyncio` extra) | Lightweight in-process micro-threads |
| h11 | MIT | httpcore | HTTP/1.1 protocol implementation |
| httpcore | BSD-3-Clause | httpx | Low-level HTTP transport under httpx |
| mako | MIT | alembic | Template language; renders Alembic's migration script template |
| markupsafe | BSD-3-Clause | mako | Safe escaping of untrusted strings in markup |
| markdown-it-py | MIT (classifier only) | rich | Markdown parser |
| mdurl | MIT (classifier only) | markdown-it-py | Markdown URL utilities |
| pydantic-core | MIT | pydantic | Rust core of pydantic validation and serialization |
| pygments | BSD-2-Clause | rich | Syntax highlighting |
| python-dotenv | BSD-3-Clause | pydantic-settings | Reads `.env` files |
| requests | Apache-2.0 | tldextract | HTTP client; used when tldextract fetches the suffix list |
| requests-file | Apache 2.0 (Apache-2.0) | tldextract | `file://` transport adapter for requests |
| rich | MIT | typer | Terminal formatting: rich text, tables, progress bars |
| shellingham | ISC License (ISC) | typer | Detects the surrounding shell |
| typing-extensions | PSF-2.0 | alembic, anyio (Python below 3.15), pydantic, pydantic-core, pydantic-settings, sqlalchemy, typing-inspection | Backported and experimental type hints |
| typing-inspection | MIT | pydantic, pydantic-settings | Runtime typing introspection |
| urllib3 | MIT | requests | HTTP library under requests |

## Development

Direct dependencies (`[dependency-groups] dev` in `backend/pyproject.toml`).

| Package | Licence | Purpose |
|---|---|---|
| ruff | MIT | Formatter and linter |
| mypy | MIT | Static type checking (strict); bundles the typeshed stubs, which are under the Apache license |
| pytest | MIT | Test runner |
| pytest-asyncio | Apache-2.0 | Async tests (`asyncio_mode = "auto"`) |
| pytest-cov | MIT | Coverage collection under pytest |
| hypothesis | MPL-2.0 | Property-based tests |
| import-linter | BSD-2-Clause | Layering contracts between packages |
| pre-commit | MIT | Git hook runner |
| types-openpyxl | Apache-2.0 | Type stubs for openpyxl, read by mypy |

Transitive packages.

| Package | Licence | Needed by | Purpose |
|---|---|---|---|
| ast-serialize | MIT | mypy | Python bindings for mypy AST serialization |
| cfgv | MIT | pre-commit | Validates configuration and produces human readable error messages |
| click | BSD-3-Clause | import-linter | Command-line interface toolkit |
| coverage | Apache-2.0 | pytest-cov | Code coverage measurement |
| distlib | PSF-2.0 | virtualenv | Distribution utilities |
| grimp | BSD 2-Clause License (BSD-2-Clause) | import-linter | Builds a queryable graph of the imports between packages |
| identify | MIT | pre-commit | File identification |
| iniconfig | MIT | pytest | INI-style configuration parsing |
| librt | MIT | mypy (not on PyPy) | Mypyc runtime library |
| mypy-extensions | MIT | mypy, librt | Type system extensions checked by mypy |
| nodeenv | BSD (BSD-3-Clause text in LICENSE) | pre-commit | Node.js virtual environment builder |
| packaging | Apache-2.0 or BSD-2-Clause (dual) | pytest, virtualenv | Core utilities for Python packages |
| pathspec | MPL-2.0 (classifier only) | mypy | Gitignore-style pattern matching of file paths |
| platformdirs | MIT | virtualenv | Platform-specific directories |
| pluggy | MIT | pytest, pytest-cov | Plugin and hook calling mechanisms |
| python-discovery | MIT | virtualenv | Python interpreter discovery |
| pyyaml | MIT | pre-commit | YAML parser and emitter |
| sortedcontainers | Apache 2.0 (Apache-2.0) | hypothesis | Sorted list, dict and set |
| virtualenv | MIT | pre-commit | Virtual environment builder for the hook environments |

Also needed by development tools, and already listed under Runtime: `colorama` (pytest, Windows
only), `filelock` (virtualenv), `pygments` (pytest), `rich` (import-linter), `typing-extensions`
(mypy).

## Build backend

| Package | Licence | Purpose |
|---|---|---|
| uv_build | MIT or Apache-2.0 (dual) | Builds the `leadatlas` package (src layout). Required as >=0.11,<0.12 (0.11.3 verified); not in `uv.lock`, because build requirements are not locked. Licence from the version-specific PyPI record |

## Pre-commit hooks (not Python dependencies of the package)

| Hook repository | Licence | Purpose |
|---|---|---|
| pre-commit/pre-commit-hooks | MIT | End-of-file, whitespace, large-file (500 KB), private-key checks |
| astral-sh/ruff-pre-commit | MIT | ruff format and lint |
| gitleaks/gitleaks | MIT | Secret scan |

## External tool run at runtime (not in `uv.lock`)

`leadatlas overture import` runs `uvx --from overturemaps==2.1.1 overturemaps` (`opendata/download.py`)
in its own environment, with only an allow-listed set of environment variables. Only the client's
version is pinned: `uvx` resolves its dependencies, so their versions can change. The versions and
licences below are the `METADATA` and bundled licence files of the environment found in the local
uv cache on 2026-12-07 (macOS arm64). Wheels for other platforms were not inspected.

| Package | Version seen | Licence | Needed by |
|---|---|---|---|
| overturemaps | 2.1.1 | MIT | leadatlas (`opendata`) |
| click | 8.5.1 | BSD-3-Clause | overturemaps |
| colorama | 0.4.6 | BSD (classifier only) | overturemaps |
| numpy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 (**needs owner decision**) | overturemaps, shapely |
| orjson | 3.13.0 | MPL-2.0 AND (Apache-2.0 OR MIT) | overturemaps |
| pyarrow | 26.0.1 | Apache-2.0; bundled third-party components listed in its `LICENSE.txt` were not reviewed one by one (unverified) | overturemaps |
| pyfiglet | 1.0.4 | MIT | overturemaps |
| shapely | 2.2.0 | BSD-3-Clause; the wheel bundles GEOS, **LGPL-2.1** (**needs owner decision**) | overturemaps |
| tqdm | 4.70.1 | MPL-2.0 AND MIT | overturemaps |

### Data

Overture Maps places are third-party data, not a package. This repository records their licence as
CDLA-Permissive-2.0 or Apache-2.0, depending on the original source; that has **not been verified**
against Overture's terms. The web page and every CSV row carrying this data name the source.

## Needs a decision


Every package in `uv.lock` and the build backend has a determined licence within the permitted set
(checked 2026-11-28). Open for the owner, all in the external tool above:

- GEOS inside the `shapely` wheel is LGPL-2.1, which is not on the permitted list.
- `numpy` declares 0BSD, Zlib and CC0-1.0 for parts of itself; none of the three is on the list.
  Its `LICENSE.txt` also names a bundled libgfortran (GPL-3.0-or-later with the GCC runtime
  exception) in `numpy/.dylibs`; the inspected install has no such folder, other platforms may.
