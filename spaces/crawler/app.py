"""Neutron Unified Search Engine & Crawler Microservice (FastAPI)."""

import asyncio
from contextlib import asynccontextmanager
import hmac
import json
import time
from typing import Any, AsyncGenerator, Coroutine, Dict, List, Optional, Set, Tuple
import urllib.parse
import weakref

from curl_cffi.requests import AsyncSession
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
import httpx
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

try:
    from .bloom import URLBloomFilter
    from .compression import compress_text, decompress_text
    from .config import settings
    from .db_turso import score_document_relevance, turso_crawler_client
    from .dedup import (
        canonicalize_url,
        compute_simhash,
        extract_domain_host,
        hash_domain,
        hash_url,
    )
    from .discovery import (
        close_discovery_client,
        discover_seed_urls,
        discover_seed_urls_detailed,
    )
    from .logging_utils import get_logger
    from .middleware import configure_middleware, limiter
    from .parser import is_waf_challenge_page, is_waf_or_empty_page, parse_page_content
    from .robots import robots_manager
    from .sitemap import discover_sitemap_urls
    from .url_safety import normalize_public_http_url
    from .wiki_search import get_prefetched_page
    from .synthesis import (
        MODE_DOMAINS,
        attach_synthesis_and_excerpts,
        extract_query_focused_snippet,
        filter_hits_by_mode,
        sort_hits_by_relevance,
    )
except ImportError:
    from bloom import URLBloomFilter
    from compression import compress_text, decompress_text
    from config import settings
    from db_turso import score_document_relevance, turso_crawler_client
    from dedup import (
        canonicalize_url,
        compute_simhash,
        extract_domain_host,
        hash_domain,
        hash_url,
    )
    from discovery import (
        close_discovery_client,
        discover_seed_urls,
        discover_seed_urls_detailed,
    )
    from logging_utils import get_logger
    from middleware import configure_middleware, limiter
    from parser import is_waf_challenge_page, is_waf_or_empty_page, parse_page_content
    from robots import robots_manager
    from sitemap import discover_sitemap_urls
    from url_safety import normalize_public_http_url
    from wiki_search import get_prefetched_page
    from synthesis import (
        MODE_DOMAINS,
        attach_synthesis_and_excerpts,
        extract_query_focused_snippet,
        filter_hits_by_mode,
        sort_hits_by_relevance,
    )

import os

logger = get_logger("neutron.crawler")

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_TEMPLATES_DIR = os.path.join(_BASE_DIR, "templates")
_STATIC_DIR = os.path.join(_BASE_DIR, "static")
_UI_ASSETS_DIR = os.path.join(_STATIC_DIR, "ui-assets")
_REACT_INDEX = os.path.join(_STATIC_DIR, "index.html")
templates = Jinja2Templates(directory=_TEMPLATES_DIR)

_START_TIME = time.time()
_RETRY_BACKOFF = (0.5, 1.5, 3.0)
_AUTHORITATIVE_DOMAINS = (
    ".edu",
    ".gov",
    "wikipedia.org",
    "arxiv.org",
    "github.com",
    "mozilla.org",
    "python.org",
    "rust-lang.org",
    "w3.org",
)

url_bloom = URLBloomFilter(
    capacity=settings.BLOOM_CAPACITY,
    fp_rate=settings.BLOOM_FP_RATE,
)
_jit_semaphore = asyncio.Semaphore(max(1, settings.MAX_CONCURRENT_JIT_FETCHES))
_seen_sitemap_domains: Set[str] = set()
_waf_domain_cooldown: Dict[str, float] = {}
_waf_domain_refusals: Dict[str, Set[str]] = {}
_REFUSALS_BEFORE_FULL_COOLDOWN = 3
_SHORT_COOLDOWN_SECONDS = 300.0
_bg_worker_task: Optional[asyncio.Task] = None
_background_tasks: Set[asyncio.Task] = set()

# Live search stops waiting for slow sites this long after it has enough to answer from
_ENOUGH_PAGES = 4
_STRAGGLER_GRACE_SECONDS = 0.5


def _get_active_waf_domains() -> Set[str]:
    """Return currently cooled-down anti-bot domains and prune expired entries."""
    now = time.time()
    expired = [d for d, exp in _waf_domain_cooldown.items() if exp <= now]
    for d in expired:
        _waf_domain_cooldown.pop(d, None)
    return set(_waf_domain_cooldown.keys())


def _mark_waf_domain(domain: str, seconds: Optional[float] = None) -> None:
    """Temporarily avoid wasting live JIT slots on hard WAF-blocking domains."""
    if not domain or domain == "unknown":
        return
    if len(_waf_domain_cooldown) >= 2000:
        _waf_domain_cooldown.clear()
    duration = settings.WAF_COOLDOWN_SECONDS if seconds is None else seconds
    _waf_domain_cooldown[domain] = time.time() + duration


def _note_blocked_fetch(domain: str, url: str, status: Optional[int], challenged: bool) -> None:
    """Pause a site only on evidence that it blocks crawlers.

    A missing page, a timeout or an empty page says nothing about the rest of the
    site, so none of those may pause it. A refusal pauses it briefly, and refusals on
    several different pages pause it for the full cooldown.
    """
    if challenged:
        _mark_waf_domain(domain)
        return
    if status not in (401, 403, 429):
        return
    if len(_waf_domain_refusals) >= 2000:
        _waf_domain_refusals.clear()
    refused = _waf_domain_refusals.setdefault(domain, set())
    refused.add(url)
    if status != 429 and len(refused) >= _REFUSALS_BEFORE_FULL_COOLDOWN:
        _waf_domain_refusals.pop(domain, None)
        _mark_waf_domain(domain)
    elif status == 429 or len(refused) > 1:
        _mark_waf_domain(domain, _SHORT_COOLDOWN_SECONDS)


async def wait_for_pages(tasks: List["asyncio.Task[Any]"], deadline_seconds: float) -> None:
    """Wait for page tasks up to a deadline, without holding results for stragglers.

    Once enough pages are readable, the remaining sites get only a short grace period.
    Tasks that do not finish are cancelled.
    """
    pending: Set["asyncio.Task[Any]"] = set(tasks)
    limit = time.monotonic() + deadline_seconds
    shortened = False
    try:
        while pending:
            remaining = limit - time.monotonic()
            if remaining <= 0:
                break
            _, pending = await asyncio.wait(
                pending, timeout=remaining, return_when=asyncio.FIRST_COMPLETED
            )
            if not shortened:
                readable = sum(
                    1
                    for task in tasks
                    if task.done()
                    and not task.cancelled()
                    and task.exception() is None
                    and task.result()
                )
                if readable >= _ENOUGH_PAGES:
                    shortened = True
                    limit = min(limit, time.monotonic() + _STRAGGLER_GRACE_SECONDS)
    finally:
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)


class JITCrawlRequest(BaseModel):
    """Validated payload schema for internal on-demand crawl triggers."""

    query: str = Field(..., min_length=1, max_length=256)
    max_pages: int = Field(8, ge=1, le=20)


def _fire_and_log(coro: Coroutine[Any, Any, Any], task_name: str) -> asyncio.Task:
    """Schedule a background task and log any unhandled exception."""
    task = asyncio.create_task(coro)
    _background_tasks.add(task)  # the event loop alone does not keep tasks alive
    task.add_done_callback(_background_tasks.discard)

    def _on_done(done_task: asyncio.Task) -> None:
        try:
            exc = done_task.exception()
            if exc is not None:
                logger.warning("background_task_failed", task=task_name, error=str(exc))
        except asyncio.CancelledError:
            pass

    task.add_done_callback(_on_done)
    return task


def verify_internal_auth(
    authorization: Optional[str] = Header(None),
) -> None:
    """Verify bearer token from internal callers using constant-time comparison."""
    expected_key = settings.INTERNAL_API_KEY
    if not expected_key:
        raise HTTPException(
            status_code=503,
            detail="Internal authentication is not configured on this server.",
        )

    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing authorization header")

    token = authorization.split(" ", 1)[1].strip()
    if not hmac.compare_digest(token.encode("utf-8"), expected_key.encode("utf-8")):
        raise HTTPException(status_code=403, detail="Invalid internal API key")


def compute_opic_authority(url: str, extracted: Dict[str, Any]) -> float:
    """Compute a bounded [0.1, 0.95] authority score from domain & content signals."""
    score = 0.25
    parsed = urllib.parse.urlsplit(url)
    host = parsed.netloc.lower()

    if parsed.scheme == "https":
        score += 0.05
    if any(host.endswith(suffix) or suffix in host for suffix in _AUTHORITATIVE_DOMAINS):
        score += 0.25

    depth = len([seg for seg in parsed.path.split("/") if seg])
    if depth <= 2:
        score += 0.05

    text_len = len(extracted.get("text", ""))
    if text_len >= 1500:
        score += 0.15
    elif text_len >= 400:
        score += 0.08

    if extracted.get("author") or extracted.get("published_at"):
        score += 0.10

    return round(min(0.95, max(0.1, score)), 3)


async def fetch_with_retry(
    session: AsyncSession,
    url: str,
    max_retries: int = settings.MAX_RETRY_ATTEMPTS,
    base_timeout: float = settings.FETCH_TIMEOUT_SECONDS,
) -> Optional[Any]:
    """Fetch a prevalidated page, validating every redirect before following it."""
    attempts = max(1, max_retries)
    for attempt in range(attempts):
        timeout = base_timeout + (attempt * 1.5)
        try:
            current_url = url
            response = None
            for redirect_count in range(6):
                response = await session.get(
                    current_url,
                    timeout=timeout,
                    allow_redirects=False,
                )
                if response.status_code not in (301, 302, 303, 307, 308):
                    break
                location = response.headers.get("location")
                if not location or redirect_count == 5:
                    return response
                next_url = urllib.parse.urljoin(current_url, location)
                current_url = await normalize_public_http_url(next_url)
                if not await robots_manager.is_allowed(current_url):
                    logger.info("redirect_robots_disallowed", url=current_url)
                    return None
            if response.status_code == 200:
                return response
            if response.status_code in (429, 502, 503, 504) and attempt < attempts - 1:
                delay = _RETRY_BACKOFF[min(attempt, len(_RETRY_BACKOFF) - 1)]
                logger.info(
                    "fetch_retry_backoff",
                    url=url,
                    status=response.status_code,
                    attempt=attempt + 1,
                    delay=delay,
                )
                await asyncio.sleep(delay)
                continue
            return response
        except Exception as exc:
            if attempt < attempts - 1:
                delay = _RETRY_BACKOFF[min(attempt, len(_RETRY_BACKOFF) - 1)]
                logger.debug(
                    "fetch_exception_retrying",
                    url=url,
                    attempt=attempt + 1,
                    error=str(exc),
                )
                await asyncio.sleep(delay)
            else:
                logger.warning("fetch_exhausted_retries", url=url, error=str(exc))
    return None


async def _warm_bloom_filter() -> None:
    """Pre-load indexed URLs from Turso into the in-memory Bloom filter."""
    try:
        urls = await turso_crawler_client.get_indexed_urls(limit=50000)
        count = url_bloom.add_many(urls)
        logger.info("bloom_filter_warmed", entries=count)
    except Exception as exc:
        logger.warning("bloom_warmup_failed", error=str(exc))


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Manage lifecycle: DB initialization, Bloom warm-up, and background worker."""
    global _bg_worker_task

    if settings.REQUIRE_INTERNAL_API_KEY and not settings.INTERNAL_API_KEY:
        raise RuntimeError(
            "REQUIRE_INTERNAL_API_KEY is true, but INTERNAL_API_KEY is not set."
        )
    if not settings.INTERNAL_API_KEY:
        logger.warning(
            "internal_api_key_not_configured",
            detail="Internal routes (/crawl/jit) are disabled until INTERNAL_API_KEY is set.",
        )

    try:
        if turso_crawler_client.is_configured():
            await turso_crawler_client.connect()
            logger.info("turso_connected")
            await _warm_bloom_filter()
            await turso_crawler_client.recover_expired_leases()

            if settings.BACKGROUND_CRAWLER_ENABLED:
                _bg_worker_task = asyncio.create_task(background_politeness_worker())
                logger.info("background_politeness_crawler_started")
        else:
            logger.info("turso_credentials_awaiting_configuration")
    except Exception as exc:
        logger.error("lifespan_startup_error", error=str(exc), exc_info=True)

    yield

    if _bg_worker_task and not _bg_worker_task.done():
        _bg_worker_task.cancel()
        try:
            await _bg_worker_task
        except asyncio.CancelledError:
            pass
    await close_discovery_client()
    try:
        await turso_crawler_client.close()
    except Exception as exc:
        logger.warning("turso_close_error", error=str(exc))
    logger.info("neutron_shutdown_complete")


app = FastAPI(
    title="Neutron Search Engine & Crawler",
    description="Unified search gateway, real-time JIT crawler, and background frontier worker.",
    version="3.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)
configure_middleware(app)
if os.path.isdir(_UI_ASSETS_DIR):
    app.mount("/ui-assets", StaticFiles(directory=_UI_ASSETS_DIR), name="ui-assets")


# --------------------------------------------------------------------------
# 1. SEARCH ENGINE FRONTEND & PUBLIC APIS
# --------------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
async def serve_home(request: Request) -> Any:
    """Serve the compiled React search application with no-cache headers."""
    no_cache_headers = {
        "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
        "Pragma": "no-cache",
        "Expires": "0",
    }
    if os.path.isfile(_REACT_INDEX):
        return FileResponse(
            _REACT_INDEX, media_type="text/html", headers=no_cache_headers
        )
    return templates.TemplateResponse(request, "index.html", headers=no_cache_headers)


@app.get("/health")
async def health_check() -> Dict[str, Any]:
    """Health check endpoint for Hugging Face Spaces & Docker healthchecks."""
    is_worker_alive = _bg_worker_task is not None and not _bg_worker_task.done()
    return {
        "status": "ok",
        "service": "neutron-crawler-gateway",
        "version": "3.0.0",
        "turso_configured": turso_crawler_client.is_configured(),
        "background_crawler_running": is_worker_alive,
        "bloom_entries": len(url_bloom),
    }


@app.get("/trending")
async def trending_endpoint() -> Dict[str, Any]:
    """Return top trending search topics from hot_topics."""
    topics = await turso_crawler_client.get_trending_topics(limit=8)
    return {"trending": topics}


@app.get("/suggest")
async def suggest_endpoint(
    q: str = Query(..., min_length=2, max_length=64),
) -> Dict[str, Any]:
    """Return fast autocomplete suggestions from hot topics and indexed titles."""
    suggestions = await turso_crawler_client.get_autocomplete_suggestions(q, limit=6)
    return {"query": q, "suggestions": suggestions}


@app.get("/stats")
async def stats_endpoint() -> Dict[str, Any]:
    """Return live index statistics for the crawl dashboard."""
    db_stats = await turso_crawler_client.get_stats()
    is_worker_alive = _bg_worker_task is not None and not _bg_worker_task.done()
    return {
        **db_stats,
        "background_crawler_active": is_worker_alive,
        "bloom_entries": len(url_bloom),
        "uptime_seconds": int(time.time() - _START_TIME),
    }


@app.get("/privacy", response_class=HTMLResponse)
async def privacy_endpoint() -> str:
    """Serve human-readable privacy summary."""
    return (
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Neutron Privacy</title>"
        "<link href='https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&display=swap' rel='stylesheet'>"
        "<style>body{background:#000000;color:#d4d4d4;font-family:'Inter',-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;"
        "max-width:640px;margin:64px auto;padding:0 24px;line-height:1.7;font-size:15px;}"
        "h1,h2{color:#ffffff;font-weight:600;letter-spacing:-0.02em;margin-top:28px;}"
        "h1{font-size:24px;margin-top:0;}h2{font-size:16px;}"
        "a{color:#ffffff;text-decoration:underline;text-underline-offset:4px;}"
        "code{background:#111111;border:1px solid rgba(255,255,255,0.12);padding:2px 6px;border-radius:4px;color:#ffffff;}</style></head><body>"
        "<h1>Neutron Privacy</h1>"
        "<p>Neutron has no user accounts or personal search profiles. Search terms and aggregate counts are stored to power public trending topics; no user or session identifier is attached.</p>"
        "<p>Live discovery may send the query text from Neutron's server to public search providers. Hosting providers may process operational logs under their own policies. Neutron does not set tracking cookies or use advertising identifiers.</p>"
        "<h2>Local Browser Storage</h2>"
        "<p>The older search page stores recent searches and its theme preference in your browser's "
        "<code>localStorage</code>. This local copy does not change how search requests are processed by Neutron.</p>"
        "<p style='margin-top:32px;'><a href='/'>&larr; Back to Neutron</a></p></body></html>"
    )


_MODE_DOMAINS = MODE_DOMAINS


def _filter_hits_by_mode(hits: List[Dict[str, Any]], mode: str) -> List[Dict[str, Any]]:
    """Optionally narrow indexed cache hits to vertical domains when a filter mode is active."""
    return filter_hits_by_mode(hits, mode)


async def _attach_synthesis_and_excerpts(
    query: str,
    docs: List[Dict[str, Any]],
    include_markdown: bool = False,
) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Hydrate top docs from Turso payloads if needed, synthesize an answer, and format snippets."""
    return await attach_synthesis_and_excerpts(
        query,
        docs,
        include_markdown=include_markdown,
        max_sources=settings.SYNTHESIS_MAX_SOURCES,
        get_payloads_map=turso_crawler_client.get_payloads_map,
        decompress_fn=decompress_text,
    )


async def _execute_unified_search(
    clean_query: str,
    limit: int = 15,
    mode: str = "all",
    include_markdown: bool = False,
) -> Dict[str, Any]:
    """Unified fast search pipeline shared by /search and /api/research."""
    cached_raw = await turso_crawler_client.search(clean_query, limit=limit)
    cached_hits = _filter_hits_by_mode(cached_raw, mode)

    if len(cached_hits) >= settings.JIT_CACHE_THRESHOLD:
        formatted, answer = await _attach_synthesis_and_excerpts(
            clean_query, cached_hits[:limit], include_markdown=include_markdown
        )
        return {
            "query": clean_query,
            "mode": mode,
            "source": "index_cache",
            "total": len(formatted),
            "answer": answer,
            "results": formatted,
        }

    candidates = await discover_seed_urls(
        clean_query,
        max_urls=8,
        mode=mode,
        skip_domains=_get_active_waf_domains(),
    )
    jit_hits: List[Dict[str, Any]] = []

    if candidates:
        existing_urls = {h.get("url") for h in cached_hits}
        fetch_targets = [u for u in candidates if u not in existing_urls]
        if fetch_targets:
            async with AsyncSession(impersonate="chrome124") as session:
                tasks = [
                    asyncio.create_task(
                        fetch_and_index_document(
                            session,
                            url,
                            check_robots=True,
                            query=clean_query,
                            fast_live=True,
                            include_full_text=True,
                            defer_indexing=True,
                        )
                    )
                    for url in fetch_targets
                ]
                await wait_for_pages(tasks, settings.LIVE_JIT_DEADLINE_SECONDS)
                for t in tasks:
                    try:
                        item = t.result()
                        if isinstance(item, dict) and item:
                            jit_hits.append(item)
                    except (Exception, asyncio.CancelledError):
                        continue

    seen_urls: Set[str] = set()
    merged: List[Dict[str, Any]] = []
    for hit in cached_hits + jit_hits:
        url = hit.get("url")
        if url and url not in seen_urls:
            seen_urls.add(url)
            merged.append(hit)

    merged = sort_hits_by_relevance(clean_query, merged)
    trimmed = merged[:limit]
    formatted, answer = await _attach_synthesis_and_excerpts(
        clean_query, trimmed, include_markdown=include_markdown
    )
    return {
        "query": clean_query,
        "mode": mode,
        "source": "hybrid_jit",
        "total": len(formatted),
        "answer": answer,
        "results": formatted,
    }


@app.get("/search")
@limiter.limit(settings.RATE_LIMIT_SEARCH)
async def search_endpoint(
    request: Request,
    q: str = Query(..., min_length=1, max_length=256, description="Search query string"),
    limit: int = Query(15, ge=1, le=50),
    mode: str = Query("all", description="Vertical filter: all, encyclopedia, papers, code, discussions"),
) -> Dict[str, Any]:
    """Execute unified search: Turso FTS5 BM25 + fast live JIT crawl + answer synthesis."""
    clean_query = q.strip()
    if not clean_query:
        return {"query": q, "total": 0, "answer": None, "results": []}

    _fire_and_log(turso_crawler_client.record_hot_topic(clean_query), "record_hot_topic")
    return await _execute_unified_search(clean_query, limit=limit, mode=mode, include_markdown=False)


@app.get("/api/research")
@limiter.limit(settings.RATE_LIMIT_RESEARCH)
async def research_endpoint(
    request: Request,
    q: str = Query(..., min_length=1, max_length=256, description="Research query string"),
    max_results: int = Query(5, ge=1, le=15),
    include_markdown: bool = Query(True, description="Include extracted clean Markdown per source"),
    mode: str = Query("all", description="Vertical filter: all, encyclopedia, papers, code, discussions"),
) -> Dict[str, Any]:
    """Developer & AI-Agent research API returning cited answers and clean Markdown."""
    clean_query = q.strip()
    if not clean_query:
        return {"query": q, "total": 0, "answer": None, "sources": []}

    _fire_and_log(turso_crawler_client.record_hot_topic(clean_query), "record_hot_topic")
    payload = await _execute_unified_search(
        clean_query,
        limit=max_results,
        mode=mode,
        include_markdown=include_markdown,
    )
    return {
        "query": payload["query"],
        "mode": payload["mode"],
        "source": payload["source"],
        "answer": payload["answer"],
        "total": payload["total"],
        "sources": payload["results"],
    }


@app.get("/search/stream")
@limiter.limit(settings.RATE_LIMIT_STREAM)
async def search_stream(
    request: Request,
    q: str = Query(..., min_length=1, max_length=256, description="Search query"),
    mode: str = Query("all", description="Vertical filter: all, encyclopedia, papers, code, discussions"),
) -> Any:
    """Stream search results, crawl telemetry, and cited answer synthesis via SSE."""
    clean_query = q.strip()
    _fire_and_log(turso_crawler_client.record_hot_topic(clean_query), "record_hot_topic")

    async def event_generator() -> AsyncGenerator[Dict[str, str], None]:
        t_start = time.perf_counter()
        raw_cached = await turso_crawler_client.search(clean_query, limit=10)
        cached_hits = _filter_hits_by_mode(raw_cached, mode)
        index_ms = round((time.perf_counter() - t_start) * 1000)

        formatted_cached, _ = await _attach_synthesis_and_excerpts(
            clean_query, cached_hits, include_markdown=False
        )
        collected_docs: List[Dict[str, Any]] = list(cached_hits)

        yield {
            "event": "cached_results",
            "data": json.dumps(
                {
                    "count": len(formatted_cached),
                    "duration_ms": index_ms,
                    "results": formatted_cached,
                }
            ),
        }

        if len(cached_hits) < settings.JIT_CACHE_THRESHOLD and not await request.is_disconnected():
            sources = ["duckduckgo", "wikipedia", "hackernews", "arxiv", "github", "reddit"]
            if settings.BRAVE_SEARCH_API_KEY:
                sources.insert(0, "brave")

            yield {
                "event": "discovery_start",
                "data": json.dumps({"sources": sources}),
            }
            yield {
                "event": "status",
                "data": json.dumps(
                    {"message": "Discovering live web sources across search adapters..."}
                ),
            }

            discovery_queue: asyncio.Queue[Dict[str, Any]] = asyncio.Queue()

            async def _on_source(metric: Dict[str, Any]) -> None:
                await discovery_queue.put(metric)

            discovery_task = asyncio.create_task(
                discover_seed_urls_detailed(
                    clean_query,
                    max_urls=8,
                    on_source_complete=_on_source,
                    mode=mode,
                    skip_domains=_get_active_waf_domains(),
                )
            )

            while not discovery_task.done() or not discovery_queue.empty():
                if await request.is_disconnected():
                    discovery_task.cancel()
                    return
                try:
                    metric = await asyncio.wait_for(discovery_queue.get(), timeout=0.1)
                    yield {
                        "event": "discovery_result",
                        "data": json.dumps(metric),
                    }
                except asyncio.TimeoutError:
                    continue

            candidates, _ = await discovery_task
            existing_urls = {h.get("url") for h in cached_hits}
            crawl_targets = [u for u in candidates if u not in existing_urls]

            if crawl_targets:
                yield {
                    "event": "status",
                    "data": json.dumps(
                        {"message": f"Crawling {len(crawl_targets)} live web sources in parallel..."}
                    ),
                }

                crawl_events: asyncio.Queue[Dict[str, Any]] = asyncio.Queue()

                async def _crawl_with_events(
                    session: AsyncSession, target_url: str
                ) -> None:
                    domain = extract_domain_host(target_url)
                    await crawl_events.put(
                        {
                            "event": "crawl_start",
                            "data": {"url": target_url, "domain": domain},
                        }
                    )
                    t0 = time.perf_counter()
                    try:
                        allowed = await robots_manager.is_allowed(target_url)
                        if not allowed:
                            await crawl_events.put(
                                {
                                    "event": "crawl_blocked",
                                    "data": {
                                        "url": target_url,
                                        "domain": domain,
                                        "reason": "robots.txt",
                                    },
                                }
                            )
                            return

                        doc = await fetch_and_index_document(
                            session,
                            target_url,
                            check_robots=False,
                            query=clean_query,
                            fast_live=True,
                            include_full_text=True,
                            defer_indexing=True,
                        )
                        dur_ms = round((time.perf_counter() - t0) * 1000)
                        if doc:
                            collected_docs.append(doc)
                            public_doc = {k: v for k, v in doc.items() if k != "_full_text"}
                            public_doc["snippet"] = (
                                extract_query_focused_snippet(
                                    clean_query,
                                    doc.get("_full_text") or str(public_doc.get("snippet") or ""),
                                    max_len=480,
                                )
                                or str(public_doc.get("snippet") or "")[:320]
                            )
                            await crawl_events.put(
                                {
                                    "event": "crawl_success",
                                    "data": {
                                        "url": target_url,
                                        "domain": domain,
                                        "title": public_doc.get("title", domain),
                                        "duration_ms": dur_ms,
                                    },
                                }
                            )
                            await crawl_events.put(
                                {"event": "live_result", "data": public_doc}
                            )
                        else:
                            await crawl_events.put(
                                {
                                    "event": "crawl_error",
                                    "data": {
                                        "url": target_url,
                                        "domain": domain,
                                        "error": "blocked, empty, or off-topic",
                                    },
                                }
                            )
                    except Exception as exc:
                        await crawl_events.put(
                            {
                                "event": "crawl_error",
                                "data": {
                                    "url": target_url,
                                    "domain": domain,
                                    "error": str(exc)[:80],
                                },
                            }
                        )

                async with AsyncSession(impersonate="chrome124") as session:
                    crawl_tasks = [
                        asyncio.create_task(_crawl_with_events(session, url))
                        for url in crawl_targets
                    ]
                    gather_future = asyncio.gather(*crawl_tasks, return_exceptions=True)
                    deadline = time.monotonic() + settings.LIVE_JIT_DEADLINE_SECONDS

                    while not gather_future.done() or not crawl_events.empty():
                        if await request.is_disconnected():
                            for t in crawl_tasks:
                                t.cancel()
                            return
                        if time.monotonic() >= deadline and not gather_future.done():
                            for t in crawl_tasks:
                                if not t.done():
                                    t.cancel()
                            break
                        try:
                            ev = await asyncio.wait_for(crawl_events.get(), timeout=0.1)
                            yield {
                                "event": ev["event"],
                                "data": json.dumps(ev["data"]),
                            }
                        except asyncio.TimeoutError:
                            continue

                    while not crawl_events.empty():
                        ev = crawl_events.get_nowait()
                        yield {
                            "event": ev["event"],
                            "data": json.dumps(ev["data"]),
                        }

        # Emit synthesized cited answer across collected hits
        if collected_docs and not await request.is_disconnected():
            _, answer = await _attach_synthesis_and_excerpts(
                clean_query, collected_docs, include_markdown=False
            )
            if answer:
                yield {"event": "answer", "data": json.dumps(answer)}

        yield {"event": "done", "data": json.dumps({"completed": True})}

    return EventSourceResponse(event_generator())


@app.get("/doc/{url_hash}")
async def get_document(url_hash: int) -> Dict[str, Any]:
    """Retrieve full extracted markdown article directly from Turso."""
    if url_hash < -(1 << 63) or url_hash >= (1 << 63):
        raise HTTPException(status_code=400, detail="Invalid 64-bit url_hash")

    meta = await turso_crawler_client.get_document_metadata(url_hash)
    payload_bytes = await turso_crawler_client.get_document_payload(url_hash)
    if payload_bytes:
        full_markdown = decompress_text(payload_bytes)
        if full_markdown:
            return {
                "url_hash": str(url_hash),
                "url": meta.get("url") if meta else None,
                "title": meta.get("title") if meta else None,
                "crawled_at": meta.get("crawled_at") if meta else None,
                "full_markdown": full_markdown,
                "source": "turso_blob",
            }

    if not meta:
        raise HTTPException(status_code=404, detail="Document not found")

    return {
        "url_hash": str(url_hash),
        "url": meta.get("url"),
        "title": meta.get("title"),
        "crawled_at": meta.get("crawled_at"),
        "full_markdown": meta.get("snippet", ""),
        "source": "snippet_fallback",
    }


# --------------------------------------------------------------------------
# 2. CRAWLER CORE ENGINE
# --------------------------------------------------------------------------
_STORE_DELAY_SECONDS = 1.0
_store_lock_by_loop: "weakref.WeakKeyDictionary[Any, asyncio.Lock]" = weakref.WeakKeyDictionary()


async def _store_document(
    canonical: str,
    extracted: Dict[str, Any],
    opic_score: float,
    *,
    after_response: bool = False,
) -> bool:
    """Save a readable page and queue its links. Return False for a near-duplicate.

    With ``after_response`` pages are saved one at a time, after a short pause, so the
    work does not compete with the search that is still being answered.
    """
    if after_response:
        lock = _store_lock_by_loop.setdefault(asyncio.get_running_loop(), asyncio.Lock())
        await asyncio.sleep(_STORE_DELAY_SECONDS)
        async with lock:
            return await _store_document(canonical, extracted, opic_score)

    url_id = hash_url(canonical)
    domain_host = extract_domain_host(canonical)
    domain_id = hash_domain(domain_host)
    simhash_val = await asyncio.to_thread(compute_simhash, extracted["text"])

    # SimHash near-duplicate check against existing documents in same domain
    if await turso_crawler_client.is_near_duplicate(
        simhash_val=simhash_val,
        domain_hash=domain_id,
        threshold=settings.SIMHASH_HAMMING_THRESHOLD,
        exclude_url_hash=url_id,
    ):
        logger.info("simhash_near_duplicate_skipped", url=canonical, domain=domain_host)
        url_bloom.add(canonical)
        return False

    saved = await turso_crawler_client.insert_search_index(
        url_hash=url_id,
        domain_hash=domain_id,
        canonical_url=canonical,
        title=extracted["title"],
        snippet=extracted["snippet"],
        opic_authority=opic_score,
        simhash=simhash_val,
        compressed_text=compress_text(extracted["text"]),
    )
    if saved:
        url_bloom.add(canonical)

    # Filter outbound links with Bloom filter and enqueue via single batch call
    queue_payload = [
        {
            "url_hash": hash_url(link["url"]),
            "domain_hash": hash_domain(extract_domain_host(link["url"])),
            "url": link["url"],
            "priority": 0.5,
        }
        for link in (extracted.get("links") or [])[:25]
        if not url_bloom.might_contain(link["url"])
    ]
    if queue_payload:
        _fire_and_log(
            turso_crawler_client.enqueue_frontier_urls(queue_payload), "enqueue_frontier_urls"
        )
    return True


async def fetch_and_index_document(
    session: AsyncSession,
    url: str,
    check_robots: bool = True,
    skip_if_seen: bool = False,
    query: Optional[str] = None,
    fast_live: bool = False,
    include_full_text: bool = False,
    defer_indexing: bool = False,
) -> Optional[Dict[str, Any]]:
    """Fetch URL with TLS impersonation, retry, dedup, parse, and index.

    With ``defer_indexing`` the page is returned as soon as it is readable and saved
    afterwards. Live search uses it so that nobody waits for database writes.
    """
    canonical = canonicalize_url(url) or url
    prefetched = get_prefetched_page(canonical) if defer_indexing else None
    if prefetched is None:
        try:
            canonical = await normalize_public_http_url(canonical)
        except ValueError as exc:
            logger.info("unsafe_or_invalid_url_skipped", url=url, reason=str(exc))
            return None
    domain_host = extract_domain_host(canonical)
    try:
        if prefetched is None and fast_live and domain_host in _get_active_waf_domains():
            logger.debug("waf_cooldown_skipped", url=canonical, domain=domain_host)
            return None

        if skip_if_seen and url_bloom.might_contain(canonical):
            logger.debug("bloom_skip_known_url", url=canonical)
            return None

        if check_robots and prefetched is None:
            is_allowed = await robots_manager.is_allowed(canonical)
            if not is_allowed:
                logger.info("robots_disallowed", url=canonical)
                return None

        extracted: Optional[Dict[str, Any]] = None
        if prefetched is not None:
            extracted = {
                "title": prefetched["title"],
                "snippet": prefetched["text"][:1200],
                "text": prefetched["text"],
                "links": [],
            }
        status: Optional[int] = None
        challenged = False
        req_timeout = (
            settings.LIVE_FETCH_TIMEOUT_SECONDS
            if fast_live
            else settings.FETCH_TIMEOUT_SECONDS
        )
        req_retries = (
            settings.LIVE_MAX_RETRIES if fast_live else settings.MAX_RETRY_ATTEMPTS
        )
        rend_timeout = (
            settings.LIVE_RENDER_TIMEOUT_SECONDS if fast_live else 8.0
        )

        if extracted is None:
            async with _jit_semaphore:
                response = await fetch_with_retry(
                    session, canonical, max_retries=req_retries, base_timeout=req_timeout
                )
                if response is not None:
                    status = response.status_code
                    content_type = response.headers.get("content-type", "")
                    is_html = "text/html" in content_type or "application/xhtml" in content_type
                    if is_html and status in (200, 403, 429, 503):
                        parsed = parse_page_content(response.text, canonical)
                        challenged = is_waf_challenge_page(
                            parsed.get("title", ""), parsed.get("text", "")
                        )
                        if (
                            status == 200
                            and not parsed.get("is_spa_empty")
                            and not parsed.get("is_waf_blocked")
                        ):
                            extracted = parsed

                # Stage 3 Escalation: Headless Playwright Renderer for dynamic SPAs / WAF challenges
                if (
                    not extracted
                    and settings.RENDERER_SERVICE_URL
                    and settings.INTERNAL_API_KEY
                ):
                    try:
                        async with httpx.AsyncClient(timeout=rend_timeout) as client:
                            rend_resp = await client.post(
                                f"{settings.RENDERER_SERVICE_URL.rstrip('/')}/render",
                                json={"url": canonical},
                                headers={
                                    "Authorization": f"Bearer {settings.INTERNAL_API_KEY}"
                                },
                            )
                            if rend_resp.status_code == 200:
                                rendered = rend_resp.json()
                                if rendered.get("text"):
                                    extracted = {
                                        "title": rendered.get("title", canonical),
                                        "snippet": rendered.get("snippet", ""),
                                        "text": rendered.get("text", ""),
                                        "links": rendered.get("links", []),
                                    }
                            elif rend_resp.status_code == 422:
                                # The renderer reports blocked and empty pages the same way
                                status = 403
                    except Exception as exc:
                        logger.warning(
                            "renderer_escalation_failed",
                            url=canonical,
                            error=str(exc),
                        )

        if (
            not extracted
            or not extracted.get("text")
            or is_waf_or_empty_page(extracted.get("title", ""), extracted.get("text", ""))
        ):
            _note_blocked_fetch(domain_host, canonical, status, challenged)
            logger.info("waf_or_empty_skipped", url=canonical, status=status)
            return None
        _waf_domain_refusals.pop(domain_host, None)

        relevance_boost = 0.0
        if query:
            matched_cnt, relevance_boost = score_document_relevance(
                query,
                extracted.get("title", ""),
                extracted.get("snippet", ""),
                canonical,
                extracted.get("text", ""),
            )
            if matched_cnt == 0:
                logger.info("off_topic_live_skipped", url=canonical, query=query)
                return None

        url_id = hash_url(canonical)
        opic_score = compute_opic_authority(canonical, extracted)
        if defer_indexing:
            _fire_and_log(
                _store_document(canonical, extracted, opic_score, after_response=True),
                "store_document",
            )
        elif not await _store_document(canonical, extracted, opic_score):
            return None

        out_doc: Dict[str, Any] = {
            "url_hash": str(url_id),
            "url": canonical,
            "title": extracted["title"],
            "snippet": extracted["snippet"],
            "score": round(opic_score + relevance_boost, 4),
            "crawled_at": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()),
        }
        if include_full_text:
            out_doc["_full_text"] = extracted["text"]
        return out_doc
    except Exception as exc:
        logger.error("fetch_and_index_error", url=canonical, error=str(exc), exc_info=True)
        return None


@app.post("/crawl/jit", dependencies=[Depends(verify_internal_auth)])
async def crawl_jit_endpoint(request: JITCrawlRequest) -> Dict[str, Any]:
    """Execute live JIT search crawl across resilient discovery seeds."""
    candidates = await discover_seed_urls(request.query, max_urls=request.max_pages)
    if not candidates:
        return {"query": request.query, "total": 0, "results": []}

    results: List[Dict[str, Any]] = []
    async with AsyncSession(impersonate="chrome124") as session:
        tasks = [
            fetch_and_index_document(session, url, check_robots=True, query=request.query)
            for url in candidates
        ]
        outcomes = await asyncio.gather(*tasks, return_exceptions=True)

        for item in outcomes:
            if isinstance(item, dict) and item:
                results.append(item)

    return {"query": request.query, "total": len(results), "results": results}


async def _discover_domain_sitemap(target_url: str) -> None:
    """Enqueue sitemap URLs once per newly encountered domain."""
    domain = extract_domain_host(target_url)
    if not domain or domain == "unknown" or domain in _seen_sitemap_domains:
        return
    if len(_seen_sitemap_domains) > 10000:
        _seen_sitemap_domains.clear()
    _seen_sitemap_domains.add(domain)

    try:
        robots_sitemaps = await robots_manager.get_sitemaps(target_url)
        async with httpx.AsyncClient(follow_redirects=True) as client:
            sitemap_urls = await discover_sitemap_urls(
                client, domain, max_urls=30, extra_sitemap_urls=robots_sitemaps
            )
        payload = [
            {
                "url_hash": hash_url(u),
                "domain_hash": hash_domain(extract_domain_host(u)),
                "url": u,
                "priority": 0.65,
            }
            for u in sitemap_urls
            if not url_bloom.might_contain(u)
        ]
        if payload:
            await turso_crawler_client.enqueue_frontier_urls(payload)
            logger.info("sitemap_urls_enqueued", domain=domain, count=len(payload))
    except Exception as exc:
        logger.debug("sitemap_discovery_skipped", domain=domain, error=str(exc))


async def background_politeness_worker() -> None:
    """Continuous Mercator-style background frontier worker with lease recovery & session rotation."""
    await asyncio.sleep(4.0)
    empty_backoff = 10.0
    processed_count = 0

    while True:
        try:
            async with AsyncSession(impersonate="chrome124") as session:
                for _ in range(500):
                    if processed_count % 50 == 0:
                        await turso_crawler_client.recover_expired_leases()

                    leased = await turso_crawler_client.lease_next_frontier_url()
                    if leased is None:
                        await asyncio.sleep(empty_backoff)
                        empty_backoff = min(60.0, empty_backoff * 1.5)
                        continue

                    empty_backoff = 10.0
                    processed_count += 1
                    target_url = leased["url"]
                    url_id = leased["url_hash"]

                    custom_delay = await robots_manager.get_crawl_delay(target_url)
                    delay_to_wait = (
                        custom_delay
                        if custom_delay is not None
                        else settings.BACKGROUND_FETCH_INTERVAL_SECONDS
                    )

                    _fire_and_log(
                        _discover_domain_sitemap(target_url),
                        "discover_domain_sitemap",
                    )

                    outcome = await fetch_and_index_document(
                        session,
                        target_url,
                        check_robots=True,
                        skip_if_seen=True,
                    )
                    new_status = 2 if outcome is not None else 3
                    await turso_crawler_client.update_frontier_status(url_id, new_status)

                    await asyncio.sleep(delay_to_wait)

        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning("background_worker_warning", error=str(exc), exc_info=True)
            await asyncio.sleep(5.0)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=settings.PORT)
