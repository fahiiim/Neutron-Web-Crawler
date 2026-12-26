# Neutron v3.0: Distributed Web Search, Streaming Crawler & Cited Research Engine

Neutron is an open web search engine, real-time streaming crawler, and research API built with **React + TypeScript**, **FastAPI + ConnectRPC/gRPC (Protobuf)**, **Turso (LibSQL FTS5 + Zstd)**, and optional **Gemini 2.5 Flash** synthesis. The current deployment uses free-tier Render services and GitHub Pages; free services may sleep between requests.

---

## Architecture at a Glance

```mermaid
flowchart LR
    UI["GitHub Pages SPA\n(React 18 · TypeScript · Tailwind v4)"]
    GW["neutron-gateway\nREST · SSE /search/stream · GatewayService\n_TTLCache · slowapi · X-Request-Id"]
    Search["neutron-search\nConnectRPC SearchService\nFTS5 · Re-ranking · Gemini / Extractive Synthesis"]
    Crawler["neutron-crawler\nConnectRPC CrawlerService (Unary + StreamCrawl)\n6 Discovery Adapters · curl_cffi · selectolax"]
    Turso[("Turso LibSQL\nFTS5 + Zstd Markdown BLOBs")]

    UI -->|"HTTPS JSON / SSE"| GW
    GW -->|"ConnectRPC / HTTPS\nBearer Auth + X-Request-Id"| Search
    GW -->|"ConnectRPC / HTTPS\nStreamCrawl + Bearer Auth"| Crawler
    Search --> Turso
    Crawler --> Turso
```

For full component, sequence, ranking, database schema, security, and cold-start details, see **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**.

---

## Key Features (Current Stack)

- **3-Microservice ConnectRPC/gRPC Split**: Public edge gateway (`services/gateway`) talks over HTTPS ConnectRPC/Protobuf (`proto/neutron/v1/neutron.proto` → `neutron_rpc/`) to `services/search` and `services/crawler` using shared constant-time Bearer auth (`InternalAuthInterceptor` over unary and streaming RPCs).
- **Stemmed Quorum FTS5 + Concept Re-Ranking**: Strips conversational filler (`purpose`, `main`, `overview`, etc.), expands regular morphological inflections (`joining` → `join` / `joins` / `joined`) with FTS5-safe explicit `AND` grouping, boosts authoritative references, and down-ranks generic template README boilerplate.
- **Cited Grounded Synthesis (Gemini Optional + Automatic Fallback)**: Uses `gemini-2.5-flash` over REST (`GEMINI_API_KEY` on `neutron-search`, `4.5s` timeout) when configured, falling back automatically to extractive cited synthesis (`[1]..[N]`) with clickable Reader citations (`/?doc=<url_hash>`).
- **Question-Aware Passage Ranking**: Scores excerpts from the full text of every page together, so results and answers show the sentence that holds the fact instead of the top of the page. Plain Python by default; an optional 24 MB model that runs on the CPU then judges the leading excerpts.
- **Single-RPC Live Streaming (`StreamCrawl`)**: Streams real-time discovery metrics (`duckduckgo`, `wikipedia`, `hackernews`, `arxiv`, `github`, `reddit`) and parallel `curl_cffi` Chrome 124 fetches within a `< 5s` JIT deadline into SSE events (`cached_results`, `discovery_result`, `crawl_start`, `crawl_success`, `live_result`, `answer`, `done`).
- **Speed, Tracing & Zero-Tracking Privacy**: Bounded `_TTLCache` (`300s` searches, `30s` stats) with `?refresh=true` bypass, `X-Request-Id` end-to-end tracing + phase `timings`, `sessionStorage` UI cache + live `/trending` chips, `DOMPurify`-sanitized Markdown reader, zero cookies, and zero IP persistence ([PRIVACY.md](PRIVACY.md)).

---

## Answer Quality & Speed

Measured in December 2026 with 200 questions from OpenAI's public [SimpleQA](https://github.com/openai/simple-evals) set. All three services ran on one desktop computer (Intel i5-12400), with Wikipedia as the main source:

| Measure | Wikipedia over the network | Local Wikipedia index and passage model |
|---|---|---|
| Right answer in the top 5 results' excerpts | 61.5% | 67.5% |
| Right answer in the written summary | 47.0% | 53.0% |
| Right answer somewhere on a returned page | 77.0% | 75.0% |
| Time per search, median | 1.85 s | 0.48 s |
| Time per search, 90th percentile | 2.61 s | 0.89 s |

The first column is the default setup. The second needs the [local index](#6-search-a-local-copy-of-wikipedia-optional). Some of these questions were also used while tuning; on 400 others that were not, the local setup scored 70.0% in the top 5 and 59.0% in the summary.

The check is plain text matching, so these figures are not directly comparable with published scores where a language model reads the results and answers. To repeat the test against a running gateway:

```bash
python scripts/benchmark_answers.py --url http://localhost:8080 --questions 200 --per-minute 70
```

---

## Active Repository Structure

```text
├── frontend/                   # React 18 + TypeScript + Vite SPA (GitHub Pages)
├── proto/neutron/v1/           # Protobuf contracts (SearchService, CrawlerService, GatewayService)
├── neutron_rpc/neutron/v1/     # Generated ConnectRPC + Protobuf Python stubs (via scripts/gen_proto.py)
├── services/
│   ├── common/                 # Shared Pydantic config (Render URL fallback, TLS certifi) & RPC helpers
│   ├── gateway/                # Public Edge Gateway (REST + SSE + ConnectRPC + _TTLCache)
│   ├── search/                 # Search index query, re-ranking, reader lookup & Gemini/extractive synthesis
│   └── crawler/                # Parallel seed discovery, StreamCrawl RPC, curl_cffi fetcher & parser
├── spaces/crawler/             # Core search/crawler library modules imported by services/*
├── migrations/
│   └── 03_turso_fts5_schema.sql # Turso LibSQL schema (search_index, search_fts, page_payloads, etc.)
├── scripts/
│   ├── gen_proto.py            # Regenerate ConnectRPC/Protobuf Python stubs
│   ├── init_turso.py           # Initialize Turso FTS5 tables and triggers
│   ├── refresh_stale.py        # Re-crawl oldest Turso rows using current parser
│   ├── build_wiki_index.py     # Build the optional local Wikipedia index and fetch the passage model
│   ├── benchmark_answers.py    # Measure right answers and speed on public questions
│   └── security_guardrail.py   # Automated pre-commit & CI security and integrity scanner
├── tests/
│   ├── test_core.py            # Parser, FTS5, ranking, Gemini synthesis, Bloom/SimHash & endpoint tests
│   ├── test_microservices.py   # Live Uvicorn Search <-> Crawler <-> Gateway ConnectRPC & SSE tests
│   ├── test_answer_quality.py  # Passage ranking, Wikipedia search, source time limits & site pauses
│   ├── test_agent_retrieval.py # Agent retrieval protocol (/contents, /find_similar, routing, highlights)
│   └── test_security_guardrail.py # Automated pre-commit integrity and malicious pattern tests
├── docs/
│   ├── ARCHITECTURE.md         # Detailed high-level system architecture
│   └── RENDER_DEPLOY.md        # Step-by-step Render + GitHub Pages setup
├── render.yaml                 # 3-service Render Free Blueprint
└── .github/workflows/          # CI tests/migration (ci_cd.yml), Pages build (deploy_pages.yml) & security audit
```

---

## Gateway Public Endpoints

| Endpoint | Method | Description |
| :--- | :--- | :--- |
| `GET /health` | GET | Readiness probe + throttled downstream warm-up for `neutron-search` and `neutron-crawler` |
| `GET /stats` | GET | Index counters (`pages_indexed`, `domains_covered`, `frontier_pending`, `payloads_stored`, `connected`) |
| `GET /trending` | GET | Top recent hot topics from Turso |
| `GET /suggest?q=...` | GET | Query autocomplete suggestions |
| `GET /search` | GET | Unified hybrid search JSON (`results`, `answer`, `timings`, `cache_hit`, `request_id`) |
| `POST /search` | POST | **Unified Agent Retrieval search** (`type: auto|keyword`, `numResults`, `category`, `contents`, `subpages`; legacy `neural` is accepted as a keyword-search alias) |
| `POST /contents` | POST | **Agent-grade batch document extraction** returning clean Markdown, highlights, and subpages |
| `POST /findSimilar` | POST | **Similarity search** by seed URL topic and SimHash |
| `GET /search/stream` | GET | Server-Sent Events (SSE) stream backed by `QueryIndex` + `CrawlerService.StreamCrawl` |
| `GET /api/research` | GET | Developer & AI-Agent JSON endpoint returning grounded answer + full Markdown `sources` |
| `GET /doc/{url_hash}` | GET | Decompressed Markdown article from `page_payloads` (`64-bit` string hash safe in JS) |

---

## Neutron Agent Retrieval API (Unified Agent Protocol)

Neutron natively supports an open, high-performance agent retrieval protocol, allowing AI agents (LangChain, LlamaIndex, AutoGen, and custom ReAct loops) to query the index and live web with full provenance:

```python
import requests

# Connect to your Neutron Gateway instance:
url = "https://neutron-gateway.onrender.com/search"

# 1. Search with automated intent routing, subpage traversal & evaluation metrics:
payload = {
    "query": "papers on autonomous agent reasoning",
    "type": "auto",          # Automatic label; retrieval currently uses the FTS5 keyword index
    "category": "research paper",
    "numResults": 5,
    "contents": {
        "text": True,            # Extract clean, ad-free Markdown
        "highlights": True,      # Extract contextual snippet highlights
        "subpages": 2,           # Traverse & hydrate up to 2 internal child docs/pricing/guides
        "subpageTarget": ["docs", "guides", "api"],
        "livecrawl": "fallback"
    }
}

response = requests.post(url, json=payload).json()

print(f"Resolved Search Type: {response.get('resolvedSearchType')}")
print(f"Evaluation Metrics: {response.get('evaluation')}")
for res in response.get("results", []):
    print(f"[{res.get('score', 0):.2f}] {res.get('title')} -> {res.get('url')}")
    print("Highlights:", res.get("highlights", []))
    print("Subpages:", [sp.get("title") for sp in res.get("subpages", [])])

# 2. Batch content extraction:
contents_resp = requests.post(
    "https://neutron-gateway.onrender.com/contents",
    json={
        "urls": ["https://en.wikipedia.org/wiki/Artificial_intelligence"],
        "text": True,
        "highlights": {"query": "machine learning foundation"}
    }
).json()

# 3. Find similar documents across domains:
similar_resp = requests.post(
    "https://neutron-gateway.onrender.com/findSimilar",
    json={
        "url": "https://arxiv.org/abs/2206.02722",
        "numResults": 5,
        "excludeSourceDomain": True
    }
).json()
```

Interactive developer testing is available directly in the web UI via the **Retrieval Playground** tab (`frontend/src/components/PlaygroundView.tsx`).

---

## Quick Start (Local Development)

### 1. Environment & Database Initialization
```bash
cp .env.example .env
# Generate a shared internal secret:
python -c "import secrets; print(secrets.token_urlsafe(32))"
# Set TURSO_DATABASE_URL, TURSO_AUTH_TOKEN, INTERNAL_API_KEY (and optional GEMINI_API_KEY) in .env

python scripts/init_turso.py
```

### 2. Regenerate Protobuf Stubs (After Editing `proto/`)
```bash
python scripts/gen_proto.py
```

### 3. Run Checks & Full Test Suite
```bash
pip install -r requirements.txt
python -m compileall -q spaces services scripts tests neutron_rpc
python -m ruff check --select E9,F63,F7,F82,F401 spaces services scripts tests
python -m unittest discover -s tests -v
```

### 4. Run the 3 Microservices + Frontend Locally
```bash
# Terminal 1 - Search Service
PORT=8081 uvicorn services.search.app:app --host 127.0.0.1 --port 8081

# Terminal 2 - Crawler Service
PORT=8082 uvicorn services.crawler.app:app --host 127.0.0.1 --port 8082

# Terminal 3 - Edge Gateway
SEARCH_SERVICE_URL=http://127.0.0.1:8081 CRAWLER_SERVICE_URL=http://127.0.0.1:8082 PORT=8080 \
  uvicorn services.gateway.app:app --host 127.0.0.1 --port 8080

# Terminal 4 - Frontend Dev Server
cd frontend && npm install && VITE_API_BASE_URL=http://127.0.0.1:8080 npm run dev
```

### 5. Refresh Older Indexed Turso Pages (Optional Maintenance)
```bash
python scripts/refresh_stale.py --older-than-days 14 --limit 25 --dry-run
python scripts/refresh_stale.py --older-than-days 14 --limit 25
```

### 6. Search a Local Copy of Wikipedia (Optional)
This makes searches about three times faster. It needs about 45 GB of free disk space while building and 30 GB afterwards, so it does not fit on free hosting. On the test computer the download took about 50 minutes and the build 21.

```bash
pip install -r requirements-wiki-index.txt
python scripts/build_wiki_index.py download   # 13 GB, can be stopped and resumed
python scripts/build_wiki_index.py build
python scripts/build_wiki_index.py model

# Set these for the search and crawler services
export LOCAL_WIKI_INDEX=~/.local/share/neutron/wikipedia/index
export RERANK_MODEL=~/.local/share/neutron/models/ms-marco-MiniLM-L-6-v2
```

The articles are a snapshot from August 2025 ([FineWiki](https://huggingface.co/datasets/HuggingFaceFW/finewiki), CC BY-SA 4.0 and GFDL). Questions about the present, and questions the copy does not cover, still go to Wikipedia. After the build, the `parts` folder can be deleted.

---

## Deployment (Render Free + GitHub Pages)

- **Backend ([render.yaml](render.yaml))**: Deploy via Render **Blueprint** (`neutron-search`, `neutron-crawler`, `neutron-gateway`), setting `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN` on `neutron-search` and `neutron-crawler`. To enable Gemini-powered summaries, set `GEMINI_API_KEY` on **`neutron-search` → Environment**. See [docs/RENDER_DEPLOY.md](docs/RENDER_DEPLOY.md) for walkthrough instructions.
- **Frontend ([.github/workflows/deploy_pages.yml](.github/workflows/deploy_pages.yml))**: Automatically builds `frontend/` on pushes to `main` and deploys to GitHub Pages pointing at `VITE_API_BASE_URL` (`https://neutron-gateway.onrender.com` by default, or repo variable `NEUTRON_API_URL`).
- **CI/CD ([.github/workflows/ci_cd.yml](.github/workflows/ci_cd.yml))**: Runs `compileall`, `ruff`, frontend `npm run build`, all unit/integration tests, and Turso schema migration on every push to `main`.

---

## Documentation

- [docs/Neutron_Architecture_Whitepaper.pdf](docs/Neutron_Architecture_Whitepaper.pdf) ([LaTeX Source](docs/latex/neutron_architecture.tex)) — Official System Design, HLD/LLD & Cloud Architecture Whitepaper
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — Detailed High-Level System Architecture & Data Flows
- [docs/RENDER_DEPLOY.md](docs/RENDER_DEPLOY.md) — Render Free + GitHub Pages Deployment Guide
- [PRIVACY.md](PRIVACY.md) — Zero-Telemetry & Privacy Design
- [CONTRIBUTING.md](CONTRIBUTING.md) — Contribution Guidelines
