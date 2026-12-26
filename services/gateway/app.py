"""Neutron Public Edge Gateway (REST + SSE + ConnectRPC/gRPC) for Render & GitHub Pages."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from contextlib import aclosing, asynccontextmanager
from datetime import datetime, timezone
import json
import time
from typing import (
    Any,
    AsyncGenerator,
    AsyncIterator,
    Coroutine,
    Dict,
    List,
    Optional,
    Tuple,
    Union,
)
import urllib.parse
import uuid

from connectrpc.code import Code
from connectrpc.errors import ConnectError
from connectrpc.request import RequestContext
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field
from pyqwest import Client as PyqwestClient, HTTPTransport
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address
from sse_starlette.sse import EventSourceResponse
from starlette.middleware.base import BaseHTTPMiddleware
import structlog

from neutron_rpc.neutron.v1 import neutron_connect, neutron_pb
from services.common.config import GatewayServiceSettings
from spaces.crawler.dedup import canonicalize_url
from spaces.crawler.url_safety import normalize_public_http_url
from services.common.rpc import (
    answer_to_proto,
    configure_cors,
    doc_to_proto,
    evaluation_to_proto,
    internal_auth_headers,
    mount_connect_service,
    proto_to_answer,
    proto_to_doc,
    proto_to_evaluation,
    resolve_protocol,
)

try:
    from spaces.crawler.synthesis import classify_query_intent
except ImportError:
    def classify_query_intent(query: str) -> str:
        return "keyword" if len((query or "").split()) <= 2 else "neural"

settings = GatewayServiceSettings()
logger = structlog.get_logger("neutron.service.gateway")
_START_TIME = time.time()
_LAST_DOWNSTREAM_WAKE_TS = 0.0


class _TTLCache:
    """Bounded in-memory LRU+TTL response cache for hot queries and stats."""

    def __init__(self, *, maxsize: int = 256, ttl_seconds: float = 300.0) -> None:
        self._maxsize = max(1, int(maxsize))
        self._ttl = max(1.0, float(ttl_seconds))
        self._data: OrderedDict[Any, Tuple[float, Any]] = OrderedDict()

    def get(self, key: Any) -> Optional[Any]:
        entry = self._data.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if time.monotonic() >= expires_at:
            self._data.pop(key, None)
            return None
        self._data.move_to_end(key)
        return value

    def set(self, key: Any, value: Any, *, ttl_seconds: Optional[float] = None) -> None:
        ttl = self._ttl if ttl_seconds is None else max(1.0, float(ttl_seconds))
        self._data[key] = (time.monotonic() + ttl, value)
        self._data.move_to_end(key)
        while len(self._data) > self._maxsize:
            self._data.popitem(last=False)

    def clear(self) -> None:
        self._data.clear()


_search_cache = _TTLCache(maxsize=256, ttl_seconds=float(settings.CACHE_TTL_SECONDS))
_stats_cache = _TTLCache(maxsize=4, ttl_seconds=30.0)


def _ephemeral_key(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    return fwd.split(",")[0].strip() if fwd else get_remote_address(request)


limiter = Limiter(key_func=_ephemeral_key)


async def _validate_public_http_url(raw_url: str) -> str:
    """Canonicalize a URL and reject private or non-web destinations before crawling."""
    canonical = canonicalize_url(raw_url) or raw_url
    try:
        return await normalize_public_http_url(canonical)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _parse_filter_datetime(value: str, *, end_of_day: bool = False) -> Optional[datetime]:
    clean = (value or "").strip()
    if not clean:
        return None
    if len(clean) == 10:
        clean += "T23:59:59" if end_of_day else "T00:00:00"
    if clean.endswith("Z"):
        clean = f"{clean[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(clean)
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _matches_search_filters(
    url: str,
    crawled_at: str = "",
    *,
    include_domains: Optional[List[str]] = None,
    exclude_domains: Optional[List[str]] = None,
    category: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> bool:
    """Apply the same domain, source, and fetched-date filters to live crawl hits."""
    try:
        parsed = urllib.parse.urlsplit(url)
        host = (parsed.hostname or "").lower().removeprefix("www.")
        path = parsed.path.lower()
    except ValueError:
        return False

    def domain_matches(domain: str) -> bool:
        normalized = domain.strip().lower().removeprefix("www.").strip(".")
        return bool(normalized) and (host == normalized or host.endswith("." + normalized))

    if include_domains and not any(domain_matches(domain) for domain in include_domains):
        return False
    if exclude_domains and any(domain_matches(domain) for domain in exclude_domains):
        return False

    if parsed.scheme.lower() not in {"http", "https"} or not host:
        return False

    source_type = (category or "").strip().lower()
    if source_type == "github" and host != "github.com" and not host.endswith(".github.com"):
        return False
    if source_type in {"research", "research paper", "paper", "arxiv"} and not (
        host == "arxiv.org"
        or host.endswith(".edu")
        or host in {"nature.com", "science.org"}
        or host.endswith((".nature.com", ".science.org"))
    ):
        return False
    news_domains = ("bbc.com", "bbc.co.uk", "reuters.com", "nytimes.com")
    is_news_domain = any(host == domain or host.endswith("." + domain) for domain in news_domains)
    if source_type == "news" and not (
        is_news_domain
        or path in {"/news", "/article"}
        or path.startswith(("/news/", "/article/"))
    ):
        return False
    blog_domains = ("medium.com", "substack.com", "dev.to")
    is_blog_domain = any(host == domain or host.endswith("." + domain) for domain in blog_domains)
    if source_type == "blog" and not (is_blog_domain or path in {"/blog"} or path.startswith("/blog/")):
        return False

    if start_date or end_date:
        fetched = _parse_filter_datetime(crawled_at)
        if fetched is None:
            return False
        if start_date:
            start = _parse_filter_datetime(start_date)
            if start is None or fetched < start:
                return False
        if end_date:
            end = _parse_filter_datetime(end_date, end_of_day=True)
            if end is None or fetched > end:
                return False
    return True


class _PrivacyHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Any) -> Any:
        req_id = (request.headers.get("x-request-id") or "").strip()[:64] or uuid.uuid4().hex[:12]
        request.state.request_id = req_id
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Permissions-Policy", "interest-cohort=()")
        response.headers["X-Request-Id"] = req_id
        return response


def _fire_and_log(coro: Coroutine[Any, Any, Any], task_name: str) -> asyncio.Task:
    task = asyncio.create_task(coro)

    def _done(t: asyncio.Task) -> None:
        try:
            exc = t.exception()
            if exc is not None:
                logger.warning("gateway_bg_task_failed", task=task_name, error=str(exc))
        except asyncio.CancelledError:
            pass

    task.add_done_callback(_done)
    return task


def _rpc_headers(request_id: Optional[str] = None) -> Dict[str, str]:
    return internal_auth_headers(settings.INTERNAL_API_KEY, request_id=request_id)


def _get_search_client() -> neutron_connect.SearchServiceClient:
    override = getattr(app.state, "search_client", None)
    if override is not None:
        return override
    return app.state._owned_search_client


def _get_crawler_client() -> neutron_connect.CrawlerServiceClient:
    override = getattr(app.state, "crawler_client", None)
    if override is not None:
        return override
    return app.state._owned_crawler_client


def _build_clients(
    transport: HTTPTransport,
) -> Tuple[neutron_connect.SearchServiceClient, neutron_connect.CrawlerServiceClient]:
    http_client = PyqwestClient(transport=transport)
    proto = resolve_protocol(settings.RPC_PROTOCOL)
    search_client = neutron_connect.SearchServiceClient(
        settings.SEARCH_SERVICE_URL.rstrip("/"),
        protocol=proto,
        send_compression=None,
        timeout_ms=settings.RPC_TIMEOUT_MS,
        http_client=http_client,
    )
    crawler_client = neutron_connect.CrawlerServiceClient(
        settings.CRAWLER_SERVICE_URL.rstrip("/"),
        protocol=proto,
        send_compression=None,
        timeout_ms=settings.RPC_TIMEOUT_MS,
        http_client=http_client,
    )
    return search_client, crawler_client


def _is_remote_downstream(url: str) -> bool:
    """Return True if downstream URL points to remote PaaS (Render, Fly, etc.) subject to cold starts."""
    low = (url or "").lower()
    return not any(h in low for h in ("127.0.0.1", "localhost", "0.0.0.0", "testserver"))


def _index_is_enough(
    cached_docs: List[Dict[str, Any]], cached_resp: Optional[neutron_pb.QueryIndexResponse]
) -> bool:
    """Trust the stored index alone only when its pages match the question well."""
    if cached_resp is None or len(cached_docs) < settings.JIT_CACHE_THRESHOLD:
        return False
    answer = proto_to_answer(cached_resp.answer, has_answer=cached_resp.has_answer)
    return bool(answer) and (answer.get("evaluation") or {}).get("relevance_grade") == "High"


class _EarlyStream:
    """Start reading a stream now, so its work overlaps with what runs before it is used."""

    _END = object()

    def __init__(self, stream: AsyncIterator[Any]) -> None:
        self._queue: "asyncio.Queue[Any]" = asyncio.Queue()
        self._task = asyncio.create_task(self._read(stream))

    async def _read(self, stream: AsyncIterator[Any]) -> None:
        try:
            async for item in stream:
                await self._queue.put(item)
        except Exception as exc:
            await self._queue.put(exc)
        else:
            await self._queue.put(self._END)

    async def __aiter__(self) -> AsyncGenerator[Any, None]:
        while True:
            item = await self._queue.get()
            if item is self._END:
                return
            if isinstance(item, Exception):
                raise item
            yield item

    async def close(self) -> None:
        """Stop reading. Safe to call more than once."""
        self._task.cancel()
        await asyncio.gather(self._task, return_exceptions=True)


async def _execute_gateway_search(
    clean_query: str,
    *,
    limit: int = 15,
    mode: str = "all",
    search_type: str = "auto",
    category: Optional[str] = None,
    start_published_date: Optional[str] = None,
    end_published_date: Optional[str] = None,
    subpages: int = 0,
    subpage_targets: Optional[List[str]] = None,
    livecrawl: str = "fallback",
    include_markdown: bool = False,
    refresh: bool = False,
    include_domains: Optional[List[str]] = None,
    exclude_domains: Optional[List[str]] = None,
    request_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Coordinate SearchService + CrawlerService over ConnectRPC/gRPC with TTL caching & timings."""
    st_clean = (search_type or "auto").strip().lower()
    if st_clean == "auto":
        resolved_search_type = classify_query_intent(clean_query)
    elif st_clean in ("keyword", "neural"):
        resolved_search_type = st_clean
    else:
        resolved_search_type = "auto"

    inc_tuple = tuple(sorted(include_domains or []))
    exc_tuple = tuple(sorted(exclude_domains or []))
    cache_key = (
        "json",
        clean_query.lower(),
        mode,
        limit,
        include_markdown,
        inc_tuple,
        exc_tuple,
        resolved_search_type,
        category,
        start_published_date,
        end_published_date,
        subpages,
    )
    if not refresh:
        cached_payload = _search_cache.get(cache_key)
        if cached_payload is not None:
            return {
                **cached_payload,
                "cache_hit": True,
                "request_id": request_id or "",
            }

    total_t0 = time.perf_counter()
    search_client = _get_search_client()
    crawler_client = _get_crawler_client()
    headers = _rpc_headers(request_id)

    _fire_and_log(
        search_client.record_hot_topic(
            neutron_pb.RecordHotTopicRequest(query=clean_query),
            headers=headers,
        ),
        "record_hot_topic",
    )

    async def query_index() -> neutron_pb.QueryIndexResponse:
        """Query the stored index, retrying once while a sleeping service wakes up."""
        attempts = 2 if _is_remote_downstream(settings.SEARCH_SERVICE_URL) else 1
        for attempt in range(attempts):
            try:
                return await search_client.query_index(
                    neutron_pb.QueryIndexRequest(
                        query=clean_query,
                        limit=limit,
                        mode=mode,
                        include_markdown=include_markdown,
                        include_domains=include_domains or [],
                        exclude_domains=exclude_domains or [],
                        search_type=resolved_search_type,
                        category=category or "",
                        start_published_date=start_published_date or "",
                        end_published_date=end_published_date or "",
                        subpages=subpages,
                        subpage_targets=subpage_targets or [],
                    ),
                    headers=headers,
                )
            except Exception:
                if attempt == attempts - 1:
                    raise
                _maybe_wake_downstream()
                await asyncio.sleep(1.5)
        raise RuntimeError("unreachable")

    async def crawl_live() -> List[neutron_pb.SearchDocument]:
        """Search the live web, retrying once while a sleeping service wakes up."""
        attempts = 2 if _is_remote_downstream(settings.CRAWLER_SERVICE_URL) else 1
        for attempt in range(attempts):
            try:
                response = await crawler_client.discover_and_crawl(
                    neutron_pb.DiscoverAndCrawlRequest(
                        query=clean_query,
                        max_pages=8,
                        mode=mode,
                        include_full_text=True,
                    ),
                    headers=headers,
                )
                return list(response.documents)
            except Exception as exc:
                if attempt < attempts - 1:
                    _maybe_wake_downstream()
                    await asyncio.sleep(2.0)
                else:
                    logger.warning(
                        "gateway_crawler_rpc_failed", request_id=request_id, error=str(exc)
                    )
        return []

    search_ok = True
    search_err = ""
    cached_resp = None
    cached_docs: List[Dict[str, Any]] = []
    live_proto_docs: List[neutron_pb.SearchDocument] = []
    crawl_ms = 0
    started = time.perf_counter()
    # Both run together, so a question the index cannot answer loses no time
    crawl_task = asyncio.create_task(crawl_live()) if livecrawl != "never" else None
    try:
        try:
            cached_resp = await query_index()
            cached_docs = [proto_to_doc(d, include_full_text=False) for d in cached_resp.results]
        except Exception as exc:
            search_ok = False
            search_err = str(exc)
            logger.warning("gateway_search_rpc_failed", request_id=request_id, error=search_err)
        index_ms = round((time.perf_counter() - started) * 1000)

        should_crawl = crawl_task is not None and (
            livecrawl == "always" or refresh or not _index_is_enough(cached_docs, cached_resp)
        )
        if should_crawl and crawl_task is not None:
            live_proto_docs = await crawl_task
            crawl_ms = round((time.perf_counter() - started) * 1000)
    finally:
        if crawl_task is not None and not crawl_task.done():
            crawl_task.cancel()
            await asyncio.gather(crawl_task, return_exceptions=True)

    if not should_crawl and cached_resp is not None:
        total_ms = round((time.perf_counter() - total_t0) * 1000)
        payload = {
            "query": clean_query,
            "mode": mode,
            "source": "index_cache",
            "total": len(cached_docs),
            "answer": proto_to_answer(cached_resp.answer, has_answer=cached_resp.has_answer),
            "results": cached_docs[:limit],
            "resolvedSearchType": resolved_search_type,
            "resolved_search_type": resolved_search_type,
            "cache_hit": False,
            "request_id": request_id or "",
            "timings": {"index_ms": index_ms, "crawl_ms": 0, "synth_ms": 0, "total_ms": total_ms},
        }
        if payload["results"]:
            _search_cache.set(cache_key, payload)
        return payload

    live_proto_docs = [
        doc
        for doc in live_proto_docs
        if _matches_search_filters(
            doc.url,
            doc.crawled_at,
            include_domains=include_domains,
            exclude_domains=exclude_domains,
            category=category,
            start_date=start_published_date,
            end_date=end_published_date,
        )
    ]

    if not search_ok and not live_proto_docs:
        _maybe_wake_downstream()
        raise HTTPException(
            status_code=503,
            detail=f"Search backend unavailable: {search_err or 'connection failed'}",
        )

    if not live_proto_docs:
        total_ms = round((time.perf_counter() - total_t0) * 1000)
        ans_dict = (
            proto_to_answer(cached_resp.answer, has_answer=cached_resp.has_answer)
            if cached_resp is not None
            else None
        )
        eval_dict = (
            proto_to_evaluation(getattr(cached_resp, "evaluation", None))
            if cached_resp is not None
            else None
        )
        if not eval_dict and ans_dict and ans_dict.get("evaluation"):
            eval_dict = ans_dict["evaluation"]
        payload = {
            "query": clean_query,
            "mode": mode,
            "source": "hybrid_jit",
            "total": len(cached_docs),
            "answer": ans_dict,
            "evaluation": eval_dict,
            "results": cached_docs[:limit],
            "resolvedSearchType": resolved_search_type,
            "resolved_search_type": resolved_search_type,
            "cache_hit": False,
            "request_id": request_id or "",
            "timings": {"index_ms": index_ms, "crawl_ms": crawl_ms, "synth_ms": 0, "total_ms": total_ms},
        }
        if payload["results"]:
            _search_cache.set(cache_key, payload)
        return payload

    # Merge unique hits, letting fresh live docs replace stale cached entries on refresh
    live_by_url: Dict[str, neutron_pb.SearchDocument] = {
        ld.url: ld for ld in live_proto_docs if ld.url
    }
    combined_proto: List[neutron_pb.SearchDocument] = []
    seen_urls: set[str] = set()
    for d in cached_docs:
        u = d.get("url")
        if not u or u in seen_urls:
            continue
        seen_urls.add(u)
        combined_proto.append(live_by_url.get(u) or doc_to_proto(d, include_full_text=False))
    for ld in live_proto_docs:
        if ld.url and ld.url not in seen_urls:
            seen_urls.add(ld.url)
            combined_proto.append(ld)

    synth_pool = combined_proto[: max(limit, 16)]
    synth_ms = 0
    if search_ok:
        synth_t0 = time.perf_counter()
        try:
            synth_resp = await search_client.synthesize_answer(
                neutron_pb.SynthesizeAnswerRequest(
                    query=clean_query,
                    documents=synth_pool,
                    include_markdown=include_markdown,
                    max_sentences=settings.SYNTHESIS_MAX_SOURCES,
                ),
                headers=headers,
            )
            synth_ms = round((time.perf_counter() - synth_t0) * 1000)
            total_ms = round((time.perf_counter() - total_t0) * 1000)
            ans_dict = proto_to_answer(synth_resp.answer, has_answer=synth_resp.has_answer)
            eval_dict = proto_to_evaluation(getattr(synth_resp, "evaluation", None))
            if not eval_dict and ans_dict and ans_dict.get("evaluation"):
                eval_dict = ans_dict["evaluation"]
            formatted = [proto_to_doc(d, include_full_text=False) for d in synth_resp.results][:limit]
            payload = {
                "query": clean_query,
                "mode": mode,
                "source": "hybrid_jit",
                "total": len(formatted),
                "answer": ans_dict,
                "evaluation": eval_dict,
                "results": formatted,
                "resolvedSearchType": resolved_search_type,
                "resolved_search_type": resolved_search_type,
                "cache_hit": False,
                "request_id": request_id or "",
                "timings": {
                    "index_ms": index_ms,
                    "crawl_ms": crawl_ms,
                    "synth_ms": synth_ms,
                    "total_ms": total_ms,
                },
            }
            if payload["results"]:
                _search_cache.set(cache_key, payload)
            return payload
        except Exception as exc:
            synth_ms = round((time.perf_counter() - synth_t0) * 1000)
            logger.warning("gateway_synth_rpc_failed", request_id=request_id, error=str(exc))

    fallback_docs = [proto_to_doc(d, include_full_text=False) for d in combined_proto[:limit]]
    total_ms = round((time.perf_counter() - total_t0) * 1000)
    return {
        "query": clean_query,
        "mode": mode,
        "source": "live_fallback",
        "total": len(fallback_docs),
        "answer": None,
        "evaluation": None,
        "results": fallback_docs,
        "resolvedSearchType": resolved_search_type,
        "resolved_search_type": resolved_search_type,
        "cache_hit": False,
        "request_id": request_id or "",
        "timings": {"index_ms": index_ms, "crawl_ms": crawl_ms, "synth_ms": synth_ms, "total_ms": total_ms},
    }


class GatewayServiceImpl:
    """Public ConnectRPC/gRPC mirror exposed alongside REST/SSE endpoints."""

    async def search(
        self,
        request: neutron_pb.GatewaySearchRequest,
        ctx: RequestContext,
        /,
    ) -> neutron_pb.GatewaySearchResponse:
        clean_query = (request.query or "").strip()
        if not clean_query:
            return neutron_pb.GatewaySearchResponse(query=clean_query, total=0)
        limit = max(1, min(int(request.limit or 15), 50))
        payload = await _execute_gateway_search(
            clean_query,
            limit=limit,
            mode=(request.mode or "all").strip().lower(),
            search_type=request.search_type or "auto",
            category=request.category or None,
            start_published_date=request.start_published_date or None,
            end_published_date=request.end_published_date or None,
            subpages=int(request.subpages or 0),
            subpage_targets=list(request.subpage_targets or []),
            include_markdown=bool(request.include_markdown),
            refresh=bool(request.refresh),
            include_domains=list(request.include_domains or []),
            exclude_domains=list(request.exclude_domains or []),
            request_id=ctx.request_headers.get("x-request-id"),
        )
        ans_proto, has_ans = answer_to_proto(payload.get("answer"))
        eval_proto = evaluation_to_proto(payload.get("evaluation"))
        return neutron_pb.GatewaySearchResponse(
            query=payload["query"],
            mode=payload["mode"],
            source=payload["source"],
            total=payload["total"],
            answer=ans_proto,
            has_answer=has_ans,
            results=[doc_to_proto(r) for r in payload.get("results", [])],
            evaluation=eval_proto,
        )

    async def batch_get_documents(
        self,
        request: neutron_pb.BatchGetDocumentsRequest,
        ctx: RequestContext,
        /,
    ) -> neutron_pb.BatchGetDocumentsResponse:
        return await _get_search_client().batch_get_documents(
            request, headers=_rpc_headers(ctx.request_headers.get("x-request-id"))
        )

    async def find_similar(
        self,
        request: neutron_pb.FindSimilarRequest,
        ctx: RequestContext,
        /,
    ) -> neutron_pb.FindSimilarResponse:
        return await _get_search_client().find_similar(
            request, headers=_rpc_headers(ctx.request_headers.get("x-request-id"))
        )

    async def suggest(
        self,
        request: neutron_pb.SuggestRequest,
        ctx: RequestContext,
        /,
    ) -> neutron_pb.SuggestResponse:
        return await _get_search_client().suggest(
            request, headers=_rpc_headers(ctx.request_headers.get("x-request-id"))
        )

    async def get_stats(
        self,
        request: neutron_pb.GetStatsRequest,
        ctx: RequestContext,
        /,
    ) -> neutron_pb.GetStatsResponse:
        return await _get_search_client().get_stats(
            request, headers=_rpc_headers(ctx.request_headers.get("x-request-id"))
        )

    async def get_document(
        self,
        request: neutron_pb.GetDocumentRequest,
        ctx: RequestContext,
        /,
    ) -> neutron_pb.GetDocumentResponse:
        return await _get_search_client().get_document(
            request, headers=_rpc_headers(ctx.request_headers.get("x-request-id"))
        )


def _load_tls_ca_cert() -> bytes | None:
    """Load certifi PEM root CAs so pyqwest verifies HTTPS origins inside containers."""
    try:
        import certifi

        with open(certifi.where(), "rb") as fh:
            return fh.read()
    except Exception:
        return None


def _build_http_transport() -> HTTPTransport:
    return HTTPTransport(
        tls_ca_cert=_load_tls_ca_cert(),
        tls_include_system_certs=True,
        timeout=max(10.0, settings.RPC_TIMEOUT_MS / 1000.0),
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Initialize reusable async ConnectRPC clients backed by pyqwest HTTPTransport."""
    _search_cache.clear()
    _stats_cache.clear()
    async with _build_http_transport() as transport:
        search_client, crawler_client = _build_clients(transport)
        app.state._http_client = PyqwestClient(transport=transport)
        app.state._owned_search_client = search_client
        app.state._owned_crawler_client = crawler_client
        try:
            yield
        finally:
            _search_cache.clear()
            _stats_cache.clear()
            await search_client.close()
            await crawler_client.close()


async def _ping_health(http_client: PyqwestClient, base_url: str) -> None:
    base = (base_url or "").strip().rstrip("/")
    if not base:
        return
    try:
        await http_client.get(f"{base}/health")
    except Exception:
        pass


async def _wake_downstream_health() -> None:
    http_client = getattr(app.state, "_http_client", None)
    if http_client is None:
        return
    await asyncio.gather(
        _ping_health(http_client, settings.SEARCH_SERVICE_URL),
        _ping_health(http_client, settings.CRAWLER_SERVICE_URL),
        return_exceptions=True,
    )


def _maybe_wake_downstream() -> None:
    """Throttled non-blocking ping so sleeping Render search and crawler services warm up."""
    global _LAST_DOWNSTREAM_WAKE_TS
    now = time.monotonic()
    if now - _LAST_DOWNSTREAM_WAKE_TS < 180.0:
        return
    _LAST_DOWNSTREAM_WAKE_TS = now
    _fire_and_log(_wake_downstream_health(), "wake_downstream_health")


app = FastAPI(
    title="Neutron Search Edge Gateway",
    description="Public REST, SSE, and ConnectRPC/gRPC coordinator for Render & GitHub Pages.",
    version="3.0.0",
    lifespan=lifespan,
)
app.state.limiter = limiter


@app.exception_handler(RateLimitExceeded)
async def _rate_limit_handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    return JSONResponse(
        status_code=429,
        content={"error": "rate_limit_exceeded", "detail": f"Too many requests: {exc.detail}"},
    )


@app.exception_handler(Exception)
async def _unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.error("gateway_unhandled_exception", path=str(request.url.path), error=str(exc))
    return JSONResponse(
        status_code=500,
        content={"error": "gateway_internal_error", "detail": "Internal gateway error"},
    )


configure_cors(app, settings.cors_origins_list())
app.add_middleware(_PrivacyHeadersMiddleware)
mount_connect_service(
    app, neutron_connect.GatewayServiceASGIApplication(GatewayServiceImpl())
)


@app.get("/health")
@app.get("/kaithhealth")
async def health_check() -> Dict[str, Any]:
    """Readiness probe that also triggers throttled downstream warm-up."""
    _maybe_wake_downstream()
    return {
        "status": "ok",
        "service": "neutron-gateway",
        "version": "3.0.0",
        "rpc_protocol": settings.RPC_PROTOCOL,
        "uptime_seconds": int(time.time() - _START_TIME),
    }


@app.get("/privacy", response_class=HTMLResponse)
async def privacy_endpoint() -> str:
    """Serve monochrome privacy statement."""
    return (
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Neutron Privacy</title></head><body style='background:#000000;color:#d4d4d4;"
        "font-family:-apple-system,BlinkMacSystemFont,\"Segoe UI\",Inter,sans-serif;max-width:640px;margin:64px auto;padding:0 24px;line-height:1.7;font-size:15px'>"
        "<h1 style='color:#ffffff;font-size:24px;font-weight:600;letter-spacing:-0.02em'>Neutron Privacy</h1>"
        "<p>Neutron does not create user accounts or personal search profiles. Search terms and frequency are stored in aggregate to power public trending topics; no user or session identifier is attached.</p>"
        "<p style='margin-top:28px'><a href='/' style='color:#ffffff;text-decoration:underline;text-underline-offset:4px'>&larr; Back to Neutron</a></p></body></html>"
    )


@app.get("/stats")
async def stats_endpoint(request: Request) -> Dict[str, Any]:
    """Return index metrics retrieved via SearchService ConnectRPC (cached 30s when connected)."""
    _maybe_wake_downstream()
    cached = _stats_cache.get("stats")
    if cached is not None:
        return {**cached, "uptime_seconds": int(time.time() - _START_TIME)}
    req_id = getattr(request.state, "request_id", None)
    try:
        resp = await _get_search_client().get_stats(
            neutron_pb.GetStatsRequest(), headers=_rpc_headers(req_id)
        )
        s = resp.stats
        payload = {
            "pages_indexed": int(s.pages_indexed),
            "domains_covered": int(s.domains_covered),
            "frontier_pending": int(s.frontier_pending),
            "payloads_stored": int(s.payloads_stored),
            "connected": bool(s.connected),
            "uptime_seconds": int(time.time() - _START_TIME),
        }
        if payload["connected"]:
            _stats_cache.set("stats", payload, ttl_seconds=30.0)
        return payload
    except Exception as exc:
        logger.warning("gateway_stats_rpc_failed", request_id=req_id, error=str(exc))
        return {
            "pages_indexed": 0,
            "domains_covered": 0,
            "frontier_pending": 0,
            "payloads_stored": 0,
            "connected": False,
            "uptime_seconds": int(time.time() - _START_TIME),
        }


@app.get("/suggest")
async def suggest_endpoint(
    request: Request,
    q: str = Query(..., min_length=2, max_length=64),
) -> Dict[str, Any]:
    req_id = getattr(request.state, "request_id", None)
    try:
        resp = await _get_search_client().suggest(
            neutron_pb.SuggestRequest(query=q, limit=6), headers=_rpc_headers(req_id)
        )
        return {"query": q, "suggestions": list(resp.suggestions)}
    except Exception as exc:
        logger.warning("gateway_suggest_rpc_failed", request_id=req_id, error=str(exc))
        return {"query": q, "suggestions": []}


@app.get("/trending")
async def trending_endpoint(request: Request) -> Dict[str, Any]:
    req_id = getattr(request.state, "request_id", None)
    try:
        resp = await _get_search_client().get_trending(
            neutron_pb.GetTrendingRequest(limit=8), headers=_rpc_headers(req_id)
        )
        return {
            "trending": [{"topic": t.topic, "hits": int(t.hits)} for t in resp.trending]
        }
    except Exception as exc:
        logger.warning("gateway_trending_rpc_failed", request_id=req_id, error=str(exc))
        return {"trending": []}


@app.get("/doc/{url_hash}")
async def get_document(request: Request, url_hash: str) -> Dict[str, Any]:
    """Fetch compressed full document Markdown via SearchService ConnectRPC."""
    req_id = getattr(request.state, "request_id", None)
    try:
        resp = await _get_search_client().get_document(
            neutron_pb.GetDocumentRequest(url_hash=url_hash),
            headers=_rpc_headers(req_id),
        )
    except ConnectError as exc:
        status = 400 if exc.code == Code.INVALID_ARGUMENT else 502
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Search backend unavailable: {exc}") from exc

    if not resp.found:
        raise HTTPException(status_code=404, detail="Document not found")

    return {
        "url_hash": resp.url_hash,
        "url": resp.url or None,
        "title": resp.title or None,
        "crawled_at": resp.crawled_at or None,
        "full_markdown": resp.full_markdown,
        "source": resp.source,
    }


class AgentContentsOptions(BaseModel):
    text: Optional[Union[bool, Dict[str, Any]]] = True
    highlights: Optional[Union[bool, Dict[str, Any]]] = None
    subpages: Optional[int] = 0
    subpage_target: Optional[Union[str, List[str]]] = Field(default=None, alias="subpageTarget")
    livecrawl: Optional[str] = "fallback"
    max_characters: Optional[int] = Field(default=3000, alias="maxCharacters")

    class Config:
        populate_by_name = True


class AgentSearchRequest(BaseModel):
    query: str
    type: Optional[str] = "auto"
    num_results: Optional[int] = Field(default=10, alias="numResults")
    category: Optional[str] = None
    include_domains: Optional[List[str]] = Field(default=None, alias="includeDomains")
    exclude_domains: Optional[List[str]] = Field(default=None, alias="excludeDomains")
    start_published_date: Optional[str] = Field(default=None, alias="startPublishedDate")
    end_published_date: Optional[str] = Field(default=None, alias="endPublishedDate")
    contents: Optional[Union[bool, AgentContentsOptions, Dict[str, Any]]] = None
    livecrawl: Optional[str] = "fallback"

    class Config:
        populate_by_name = True


class ContentsRequest(BaseModel):
    urls: List[str]
    text: Optional[bool] = True
    highlights: Optional[Union[bool, Dict[str, Any]]] = None
    subpages: Optional[int] = 0
    subpage_target: Optional[Union[str, List[str]]] = Field(default=None, alias="subpageTarget")
    max_characters: Optional[int] = Field(default=3000, alias="maxCharacters")
    livecrawl: Optional[str] = "fallback"

    class Config:
        populate_by_name = True


class FindSimilarRequest(BaseModel):
    url: str
    num_results: Optional[int] = Field(default=5, alias="numResults")
    limit: Optional[int] = None
    exclude_source_domain: Optional[bool] = Field(default=True, alias="excludeSourceDomain")
    contents: Optional[Union[bool, AgentContentsOptions, Dict[str, Any]]] = None

    class Config:
        populate_by_name = True


@app.get("/search")
@limiter.limit(settings.RATE_LIMIT_SEARCH)
async def search_endpoint(
    request: Request,
    q: str = Query(..., min_length=1, max_length=256),
    limit: int = Query(15, ge=1, le=50),
    mode: str = Query("all"),
    type: str = Query("auto"),
    category: Optional[str] = Query(None),
    start_published_date: Optional[str] = Query(None),
    end_published_date: Optional[str] = Query(None),
    subpages: int = Query(0, ge=0, le=10),
    refresh: bool = Query(False),
    include_domains: Optional[str] = Query(None),
    exclude_domains: Optional[str] = Query(None),
) -> Dict[str, Any]:
    """Execute unified hybrid search over ConnectRPC microservices."""
    clean_query = q.strip()
    if not clean_query:
        return {"query": q, "total": 0, "answer": None, "results": []}
    inc_list = [d.strip() for d in include_domains.split(",") if d.strip()] if include_domains else None
    exc_list = [d.strip() for d in exclude_domains.split(",") if d.strip()] if exclude_domains else None
    return await _execute_gateway_search(
        clean_query,
        limit=limit,
        mode=mode,
        search_type=type,
        category=category,
        start_published_date=start_published_date,
        end_published_date=end_published_date,
        subpages=subpages,
        refresh=refresh,
        include_domains=inc_list,
        exclude_domains=exc_list,
        request_id=getattr(request.state, "request_id", None),
    )


@app.post("/search")
@limiter.limit(settings.RATE_LIMIT_SEARCH)
async def agent_post_search(
    request: Request,
    body: AgentSearchRequest,
) -> Dict[str, Any]:
    """Unified Agent Retrieval POST /search endpoint supporting AI agents."""
    clean_query = body.query.strip()
    if not clean_query:
        return {"resolvedSearchType": "keyword", "results": [], "answer": None, "evaluation": None}

    subpages_cnt = 0
    subpage_targets: List[str] = []
    include_md = False
    livecrawl = body.livecrawl or "fallback"

    if body.contents:
        include_md = True
        if isinstance(body.contents, AgentContentsOptions):
            subpages_cnt = body.contents.subpages or 0
            if body.contents.subpage_target:
                subpage_targets = (
                    [body.contents.subpage_target]
                    if isinstance(body.contents.subpage_target, str)
                    else list(body.contents.subpage_target)
                )
            if body.contents.livecrawl:
                livecrawl = body.contents.livecrawl
        elif isinstance(body.contents, dict):
            subpages_cnt = int(body.contents.get("subpages") or 0)
            st = body.contents.get("subpage_target") or body.contents.get("subpageTarget")
            if st:
                subpage_targets = [st] if isinstance(st, str) else list(st)
            if body.contents.get("livecrawl"):
                livecrawl = str(body.contents.get("livecrawl"))

    limit = max(1, min(int(body.num_results or 10), 50))
    payload = await _execute_gateway_search(
        clean_query,
        limit=limit,
        mode="all",
        search_type=body.type or "auto",
        category=body.category,
        start_published_date=body.start_published_date,
        end_published_date=body.end_published_date,
        subpages=subpages_cnt,
        subpage_targets=subpage_targets,
        livecrawl=livecrawl,
        include_markdown=include_md,
        include_domains=body.include_domains,
        exclude_domains=body.exclude_domains,
        request_id=getattr(request.state, "request_id", None),
    )

    agent_results = []
    for doc in payload.get("results") or []:
        item: Dict[str, Any] = {
            "id": doc.get("url_hash") or doc.get("url"),
            "url": doc.get("url"),
            "title": doc.get("title"),
            "score": doc.get("score"),
            "fetchedAt": doc.get("crawled_at"),
            "author": doc.get("author") or "",
        }
        if body.contents:
            item["text"] = doc.get("full_markdown") or doc.get("snippet") or ""
            item["highlights"] = doc.get("highlights") or []
            item["subpages"] = doc.get("subpages") or []
        else:
            if doc.get("highlights"):
                item["highlights"] = doc.get("highlights")
            if doc.get("subpages"):
                item["subpages"] = doc.get("subpages")
        agent_results.append(item)

    ans_text = None
    if payload.get("answer"):
        ans_text = payload["answer"].get("summary")

    return {
        "resolvedSearchType": (
            payload.get("resolvedSearchType")
            or payload.get("resolved_search_type")
            or "keyword"
        ),
        "results": agent_results,
        "answer": ans_text,
        "evaluation": payload.get("evaluation"),
    }


@app.post("/contents")
@limiter.limit(settings.RATE_LIMIT_CONTENTS)
async def contents_endpoint(
    request: Request,
    body: ContentsRequest,
) -> Dict[str, Any]:
    """Read indexed pages and optionally crawl a small number of public URLs."""
    req_id = getattr(request.state, "request_id", None)
    raw_urls = [u.strip() for u in body.urls if u and u.strip()]
    clean_urls = [canonicalize_url(url) or url for url in raw_urls[:20]]
    if not clean_urls:
        return {"results": []}

    livecrawl = (body.livecrawl or "fallback").strip().lower()
    if livecrawl not in {"always", "fallback", "never"}:
        raise HTTPException(status_code=400, detail="livecrawl must be always, fallback, or never.")

    hl_query = ""
    if body.highlights and isinstance(body.highlights, dict):
        hl_query = str(body.highlights.get("query") or "")

    targets: List[str] = []
    if body.subpage_target:
        targets = (
            [body.subpage_target]
            if isinstance(body.subpage_target, str)
            else list(body.subpage_target)
        )

    try:
        search_client = _get_search_client()
        headers = _rpc_headers(req_id)
        max_characters = max(100, min(int(body.max_characters or 3000), 20000))
        subpages = max(0, min(int(body.subpages or 0), 5))

        async def load_contents() -> Any:
            return await search_client.batch_get_documents(
                neutron_pb.BatchGetDocumentsRequest(
                    urls=clean_urls,
                    highlight_query=hl_query,
                    max_characters=max_characters,
                    subpages=subpages,
                    subpage_targets=targets[:10],
                ),
                headers=headers,
            )

        resp = await load_contents()
        indexed_urls = {
            canonicalize_url(document.url) or document.url
            for document in resp.documents
            if document.url
        }
        crawl_candidates: List[str] = []
        if livecrawl == "always":
            crawl_candidates = clean_urls
        elif livecrawl == "fallback":
            crawl_candidates = [url for url in clean_urls if url not in indexed_urls]

        crawl_urls = crawl_candidates[:3]
        crawl_notices: List[Dict[str, str]] = []
        for raw_url in crawl_urls:
            safe_url = await _validate_public_http_url(raw_url)
            try:
                crawl_resp = await _get_crawler_client().crawl_url(
                    neutron_pb.CrawlUrlRequest(
                        url=safe_url,
                        query=hl_query,
                        fast_live=True,
                        include_full_text=True,
                        check_robots=True,
                        force_refresh=livecrawl == "always",
                    ),
                    headers=headers,
                )
                outcome = crawl_resp.outcome
                if not outcome.ok:
                    crawl_notices.append({
                        "url": safe_url,
                        "status": "blocked" if outcome.robots_blocked else "unavailable",
                        "detail": outcome.error or "The page could not be read.",
                    })
            except Exception as exc:
                logger.warning("gateway_contents_crawl_failed", request_id=req_id, url=safe_url, error=str(exc))
                crawl_notices.append({
                    "url": safe_url,
                    "status": "unavailable",
                    "detail": "The page could not be read right now.",
                })

        if crawl_urls:
            resp = await load_contents()

        return {
            "results": [
                {
                    "id": d.url_hash or d.url,
                    "url": d.url,
                    "title": d.title,
                    "fetchedAt": d.crawled_at,
                    "author": "",
                    "score": d.score or 1.0,
                    "text": d.full_markdown if body.text is not False else "",
                    "highlights": list(d.highlights),
                    "subpages": [
                        {
                            "id": sp.id,
                            "url": sp.url,
                            "title": sp.title,
                            "text": sp.text,
                        }
                        for sp in d.subpages
                    ],
                }
                for d in resp.documents
            ],
            "crawlNotices": crawl_notices,
            "crawlLimited": len(crawl_candidates) > len(crawl_urls) or len(raw_urls) > len(clean_urls),
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("gateway_contents_rpc_failed", request_id=req_id, error=str(exc))
        raise HTTPException(status_code=502, detail=f"Search service error: {exc}")


@app.post("/findSimilar")
@app.post("/find_similar")
@limiter.limit(settings.RATE_LIMIT_SIMILAR)
async def find_similar_endpoint(
    request: Request,
    body: FindSimilarRequest,
) -> Dict[str, Any]:
    """Seed similarity search discovering related documents across domains."""
    req_id = getattr(request.state, "request_id", None)
    clean_url = body.url.strip()
    if not clean_url:
        return {"seed_url": "", "results": []}

    lim = body.limit if body.limit is not None else body.num_results
    limit_val = max(1, min(int(lim or 5), 20))

    try:
        resp = await _get_search_client().find_similar(
            neutron_pb.FindSimilarRequest(
                url=clean_url,
                limit=limit_val,
                exclude_source_domain=bool(
                    body.exclude_source_domain
                    if body.exclude_source_domain is not None
                    else True
                ),
            ),
            headers=_rpc_headers(req_id),
        )
        results = []
        for d in resp.results:
            doc_dict = proto_to_doc(d)
            results.append({
                "id": doc_dict.get("url_hash") or doc_dict.get("url"),
                "url": doc_dict.get("url"),
                "title": doc_dict.get("title"),
                "score": doc_dict.get("score"),
                "fetchedAt": doc_dict.get("crawled_at"),
                "author": "",
                "highlights": doc_dict.get("highlights") or [],
                "subpages": doc_dict.get("subpages") or [],
            })
        return {
            "seed_url": clean_url,
            "results": results,
        }
    except Exception as exc:
        logger.warning("gateway_find_similar_rpc_failed", request_id=req_id, error=str(exc))
        raise HTTPException(status_code=502, detail=f"Search service error: {exc}")


@app.get("/api/research")
@limiter.limit(settings.RATE_LIMIT_RESEARCH)
async def research_endpoint(
    request: Request,
    q: str = Query(..., min_length=1, max_length=256),
    max_results: int = Query(5, ge=1, le=15),
    include_markdown: bool = Query(True),
    mode: str = Query("all"),
    refresh: bool = Query(False),
    include_domains: Optional[str] = Query(None),
    exclude_domains: Optional[str] = Query(None),
) -> Dict[str, Any]:
    """Developer & AI-Agent JSON API backed by SearchService + CrawlerService RPC."""
    clean_query = q.strip()
    if not clean_query:
        return {"query": q, "total": 0, "answer": None, "sources": []}
    inc_list = [d.strip() for d in include_domains.split(",") if d.strip()] if include_domains else None
    exc_list = [d.strip() for d in exclude_domains.split(",") if d.strip()] if exclude_domains else None
    payload = await _execute_gateway_search(
        clean_query,
        limit=max_results,
        mode=mode,
        include_markdown=include_markdown,
        refresh=refresh,
        include_domains=inc_list,
        exclude_domains=exc_list,
        request_id=getattr(request.state, "request_id", None),
    )
    return {
        "query": payload["query"],
        "mode": payload["mode"],
        "source": payload["source"],
        "answer": payload["answer"],
        "evaluation": payload.get("evaluation"),
        "total": payload["total"],
        "sources": payload["results"],
        "timings": payload.get("timings"),
        "request_id": payload.get("request_id"),
    }


@app.get("/search/stream")
@limiter.limit(settings.RATE_LIMIT_STREAM)
async def search_stream(
    request: Request,
    q: str = Query(..., min_length=1, max_length=256),
    mode: str = Query("all"),
    type: str = Query("auto"),
    category: Optional[str] = Query(None),
    subpages: int = Query(0, ge=0, le=10),
    start_published_date: Optional[str] = Query(None),
    end_published_date: Optional[str] = Query(None),
    refresh: bool = Query(False),
    include_domains: Optional[str] = Query(None),
    exclude_domains: Optional[str] = Query(None),
) -> Any:
    """Stream cached index hits, microservice StreamCrawl progress, and cited synthesis via SSE."""
    clean_query = q.strip()
    req_id = getattr(request.state, "request_id", None) or ""
    inc_list = [d.strip() for d in include_domains.split(",") if d.strip()] if include_domains else None
    exc_list = [d.strip() for d in exclude_domains.split(",") if d.strip()] if exclude_domains else None
    if not clean_query:
        async def _empty_stream() -> AsyncGenerator[Dict[str, str], None]:
            yield {
                "event": "cached_results",
                "data": json.dumps({"count": 0, "duration_ms": 0, "results": [], "cache_hit": False}),
            }
            yield {
                "event": "done",
                "data": json.dumps({"completed": True, "cache_hit": False, "request_id": req_id}),
            }

        return EventSourceResponse(_empty_stream())

    search_client = _get_search_client()
    crawler_client = _get_crawler_client()
    headers = _rpc_headers(req_id)

    _fire_and_log(
        search_client.record_hot_topic(
            neutron_pb.RecordHotTopicRequest(query=clean_query), headers=headers
        ),
        "record_hot_topic",
    )

    live_streams: List[_EarlyStream] = []

    async def event_generator() -> AsyncGenerator[Dict[str, str], None]:
        total_t0 = time.perf_counter()
        inc_tuple = tuple(sorted(inc_list or []))
        exc_tuple = tuple(sorted(exc_list or []))
        stream_cache_key = (
            "stream",
            clean_query.lower(),
            mode,
            type,
            category,
            start_published_date,
            end_published_date,
            subpages,
            inc_tuple,
            exc_tuple,
        )
        if not refresh:
            cached_stream = _search_cache.get(stream_cache_key)
            if cached_stream is not None:
                yield {
                    "event": "cached_results",
                    "data": json.dumps(
                        {
                            "count": len(cached_stream["results"]),
                            "duration_ms": 0,
                            "results": cached_stream["results"],
                            "cache_hit": True,
                        }
                    ),
                }
                if cached_stream.get("answer"):
                    yield {"event": "answer", "data": json.dumps(cached_stream["answer"])}
                if cached_stream.get("evaluation"):
                    yield {"event": "evaluation", "data": json.dumps(cached_stream["evaluation"])}
                yield {
                    "event": "done",
                    "data": json.dumps(
                        {
                            "completed": True,
                            "cache_hit": True,
                            "request_id": req_id,
                            "evaluation": cached_stream.get("evaluation"),
                            "timings": {"index_ms": 0, "crawl_ms": 0, "synth_ms": 0, "total_ms": 0},
                        }
                    ),
                }
                return

        cached_resp = None
        cached_docs: List[Dict[str, Any]] = []
        collected_proto: List[neutron_pb.SearchDocument] = []
        search_ok = True
        crawl_ok = True
        index_ms = 0
        crawl_ms = 0
        synth_ms = 0

        st_clean = (type or "auto").strip().lower()
        resolved_search_type = classify_query_intent(clean_query) if st_clean == "auto" else st_clean

        def start_live_search() -> _EarlyStream:
            return _EarlyStream(
                crawler_client.stream_crawl(
                    neutron_pb.StreamCrawlRequest(
                        query=clean_query,
                        max_pages=8,
                        mode=mode,
                        include_full_text=True,
                        force_refresh=refresh,
                    ),
                    headers=headers,
                )
            )

        # Start searching the web while the stored index is being checked
        live_streams.append(start_live_search())
        crawl_t0 = time.perf_counter()

        is_remote_search = _is_remote_downstream(settings.SEARCH_SERVICE_URL)
        search_attempts = 2 if is_remote_search else 1
        for search_attempt in range(search_attempts):
            try:
                cached_resp = await search_client.query_index(
                    neutron_pb.QueryIndexRequest(
                        query=clean_query,
                        limit=10,
                        mode=mode,
                        include_markdown=False,
                        include_domains=inc_list or [],
                        exclude_domains=exc_list or [],
                        search_type=resolved_search_type,
                        category=category or "",
                        start_published_date=start_published_date or "",
                        end_published_date=end_published_date or "",
                        subpages=subpages,
                    ),
                    headers=headers,
                )
                cached_docs = [proto_to_doc(d, include_full_text=False) for d in cached_resp.results]
                collected_proto = list(cached_resp.results)
                index_ms = int(cached_resp.duration_ms)
                cached_eval = (
                    proto_to_evaluation(getattr(cached_resp, "evaluation", None))
                    if cached_resp is not None
                    else None
                )
                search_ok = True
                break
            except Exception as exc:
                search_ok = False
                cached_eval = None
                if search_attempt < search_attempts - 1 and not await request.is_disconnected():
                    _maybe_wake_downstream()
                    await asyncio.sleep(1.5)
                else:
                    logger.warning("gateway_stream_search_rpc_failed", request_id=req_id, error=str(exc))

        yield {
            "event": "cached_results",
            "data": json.dumps(
                {
                    "count": len(cached_docs),
                    "duration_ms": index_ms,
                    "results": cached_docs,
                    "evaluation": cached_eval,
                    "cache_hit": False,
                }
            ),
        }

        should_crawl = refresh or not _index_is_enough(cached_docs, cached_resp)
        added_live = False
        if not should_crawl:
            await live_streams[-1].close()
        if should_crawl and not await request.is_disconnected():
            yield {
                "event": "discovery_start",
                "data": json.dumps(
                    {"sources": ["duckduckgo", "wikipedia", "hackernews", "arxiv", "github", "reddit"]}
                ),
            }
            yield {
                "event": "status",
                "data": json.dumps({"message": "Discovering live web sources..."}),
            }

            seen_urls = {d.get("url") for d in cached_docs if d.get("url")}
            is_remote_crawler = _is_remote_downstream(settings.CRAWLER_SERVICE_URL)
            max_crawl_attempts = 3 if is_remote_crawler else 1
            for crawl_attempt in range(max_crawl_attempts):
                if await request.is_disconnected():
                    return
                try:
                    crawl_ok = True
                    if crawl_attempt > 0:
                        live_streams.append(start_live_search())
                    async for ev in live_streams[-1]:
                        if await request.is_disconnected():
                            return
                        etype = ev.event_type
                        if etype == "discovery_result":
                            m = ev.metric
                            yield {
                                "event": "discovery_result",
                                "data": json.dumps(
                                    {
                                        "source": m.source,
                                        "urls_found": int(m.urls_found),
                                        "duration_ms": int(m.duration_ms),
                                        "status": m.status,
                                    }
                                ),
                            }
                        elif etype == "status":
                            yield {"event": "status", "data": json.dumps({"message": ev.message})}
                        elif etype == "crawl_start":
                            yield {
                                "event": "crawl_start",
                                "data": json.dumps({"url": ev.url, "domain": ev.domain}),
                            }
                        elif etype == "crawl_blocked":
                            oc = ev.outcome
                            yield {
                                "event": "crawl_blocked",
                                "data": json.dumps(
                                    {
                                        "url": ev.url,
                                        "domain": oc.domain or ev.domain,
                                        "reason": oc.error or "robots.txt",
                                    }
                                ),
                            }
                        elif etype == "crawl_success" and ev.outcome.document.url:
                            oc = ev.outcome
                            pub_doc = proto_to_doc(oc.document, include_full_text=False)
                            live_url = pub_doc.get("url")
                            passes_filters = _matches_search_filters(
                                live_url or "",
                                pub_doc.get("crawled_at") or "",
                                include_domains=inc_list,
                                exclude_domains=exc_list,
                                category=category,
                                start_date=start_published_date,
                                end_date=end_published_date,
                            )
                            if live_url and passes_filters:
                                if live_url not in seen_urls:
                                    seen_urls.add(live_url)
                                    collected_proto.append(oc.document)
                                else:
                                    collected_proto = [
                                        oc.document if d.url == live_url else d
                                        for d in collected_proto
                                    ]
                                added_live = True
                            if passes_filters:
                                yield {
                                    "event": "crawl_success",
                                    "data": json.dumps(
                                        {
                                            "url": ev.url,
                                            "domain": oc.domain or ev.domain,
                                            "title": pub_doc.get("title", oc.domain or ev.domain),
                                            "duration_ms": int(oc.duration_ms),
                                        }
                                    ),
                                }
                                yield {"event": "live_result", "data": json.dumps(pub_doc)}
                        elif etype == "crawl_error":
                            oc = ev.outcome
                            yield {
                                "event": "crawl_error",
                                "data": json.dumps(
                                    {
                                        "url": ev.url,
                                        "domain": oc.domain or ev.domain,
                                        "error": oc.error or "skipped",
                                    }
                                ),
                            }
                    # Successfully finished stream_crawl
                    break
                except Exception as exc:
                    crawl_ok = False
                    logger.warning(
                        "gateway_stream_crawler_failed",
                        request_id=req_id,
                        attempt=crawl_attempt,
                        error=str(exc),
                    )
                    if (
                        crawl_attempt < max_crawl_attempts - 1
                        and not await request.is_disconnected()
                    ):
                        _maybe_wake_downstream()
                        yield {
                            "event": "status",
                            "data": json.dumps(
                                {
                                    "message": f"Waking crawler cluster (cold-start spin up, attempt {crawl_attempt + 2}/{max_crawl_attempts})..."
                                }
                            ),
                        }
                        await asyncio.sleep(2.5)
            crawl_ms = round((time.perf_counter() - crawl_t0) * 1000)

        if not search_ok and (not should_crawl or not crawl_ok) and not collected_proto:
            _maybe_wake_downstream()
            yield {
                "event": "backend_error",
                "data": json.dumps(
                    {
                        "detail": "Search backend services are waking up or temporarily unavailable. Please retry in a few seconds.",
                        "request_id": req_id,
                    }
                ),
            }

        final_answer: Optional[Dict[str, Any]] = None
        eval_dict: Optional[Dict[str, Any]] = cached_eval
        if collected_proto and not await request.is_disconnected():
            if (
                not added_live
                and not refresh
                and cached_resp is not None
                and cached_resp.has_answer
            ):
                final_answer = proto_to_answer(cached_resp.answer, has_answer=True)
                if getattr(cached_resp, "evaluation", None) is not None:
                    eval_dict = proto_to_evaluation(cached_resp.evaluation)
                if final_answer:
                    if eval_dict and not final_answer.get("evaluation"):
                        final_answer["evaluation"] = eval_dict
                    yield {"event": "answer", "data": json.dumps(final_answer)}
            else:
                synth_t0 = time.perf_counter()
                try:
                    synth = await search_client.synthesize_answer(
                        neutron_pb.SynthesizeAnswerRequest(
                            query=clean_query,
                            documents=collected_proto[: max(12, settings.SYNTHESIS_MAX_SOURCES)],
                            include_markdown=False,
                            max_sentences=settings.SYNTHESIS_MAX_SOURCES,
                        ),
                        headers=headers,
                    )
                    final_answer = proto_to_answer(synth.answer, has_answer=synth.has_answer)
                    if getattr(synth, "evaluation", None) is not None:
                        eval_dict = proto_to_evaluation(synth.evaluation)
                    if final_answer:
                        if eval_dict and not final_answer.get("evaluation"):
                            final_answer["evaluation"] = eval_dict
                        yield {"event": "answer", "data": json.dumps(final_answer)}
                except Exception as exc:
                    logger.warning("gateway_stream_synth_failed", request_id=req_id, error=str(exc))
                synth_ms = round((time.perf_counter() - synth_t0) * 1000)

        if eval_dict:
            yield {"event": "evaluation", "data": json.dumps(eval_dict)}

        final_docs = [proto_to_doc(d, include_full_text=False) for d in collected_proto]
        if final_docs:
            _search_cache.set(
                stream_cache_key,
                {"results": final_docs, "answer": final_answer, "evaluation": eval_dict},
            )

        total_ms = round((time.perf_counter() - total_t0) * 1000)
        yield {
            "event": "done",
            "data": json.dumps(
                {
                    "completed": True,
                    "cache_hit": False,
                    "request_id": req_id,
                    "evaluation": eval_dict,
                    "timings": {
                        "index_ms": index_ms,
                        "crawl_ms": crawl_ms,
                        "synth_ms": synth_ms,
                        "total_ms": total_ms,
                    },
                }
            ),
        }

    async def closing_live_searches() -> AsyncGenerator[Dict[str, str], None]:
        """Stop any live search still running when the visitor leaves or the answer is done."""
        try:
            async with aclosing(event_generator()) as events:
                async for event in events:
                    yield event
        finally:
            for stream in live_streams:
                await stream.close()

    return EventSourceResponse(closing_live_searches())


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=settings.PORT)
