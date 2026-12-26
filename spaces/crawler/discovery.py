"""Multi-source meta-search discovery adapters resilient against rate limits.

Integrates DuckDuckGo HTML, Wikipedia full-text search, HackerNews Algolia,
Reddit public JSON, arXiv academic search, GitHub repositories, and optional Brave Search.
"""

import asyncio
import random
import re
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set, Tuple
import urllib.parse
import weakref
import xml.etree.ElementTree as ET
import httpx
from selectolax.lexbor import LexborHTMLParser

try:
    from .config import settings
    from .db_turso import normalize_search_query
    from .dedup import canonicalize_url, extract_domain_host
    from .logging_utils import get_logger
    from .parser import IGNORED_EXTENSIONS
    from .local_wiki import is_available as has_local_wiki
    from .passages import share_of_question_covered
    from .turso_wiki import turso_wiki
    from .wiki_search import get_prefetched_page, search_articles
except ImportError:
    from config import settings
    from db_turso import normalize_search_query
    from dedup import canonicalize_url, extract_domain_host
    from logging_utils import get_logger
    from parser import IGNORED_EXTENSIONS
    from local_wiki import is_available as has_local_wiki
    from passages import share_of_question_covered
    from turso_wiki import turso_wiki
    from wiki_search import get_prefetched_page, search_articles

logger = get_logger("neutron.discovery")

CHROME_USER_AGENTS = [
    (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.0.0 Safari/537.36"
    ),
    (
        "Mozilla/5.0 (X11; Linux x86_64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
]

USER_AGENT = CHROME_USER_AGENTS[0]

NEUTRON_BOT_AGENT = (
    "NeutronSearchEngine/3.0 (https://github.com/fahiiim/Neutron-Web-Crawler)"
)

_MULTI_ARTICLE_DOMAINS = {
    "en.wikipedia.org",
    "arxiv.org",
    "github.com",
    "stackoverflow.com",
}


# These sources return something for almost any query, so repeated silence means they
# are refusing this server and asking again would only slow every search down
_EMPTY_MEANS_BLOCKED = frozenset({"duckduckgo", "reddit"})
_FAILURES_BEFORE_PAUSE = 2
_source_failures: Dict[str, int] = {}
_source_paused_until: Dict[str, float] = {}

# Questions with one short factual answer, which code and paper sites rarely hold
_FACT_QUESTION_RE = re.compile(
    r"^(?:(?:in|on|at|from|by|to|for|of|during|under|with)\s+)?"
    r"(?:who|whom|whose|when|where)\b|"
    r"\b(?:what|which)\s+(?:\w+\s+){0,2}?(?:year|day|date|month|century|city|country|town|"
    r"state|age|name|surname|title|number|percentage|award|team|club|university|school)\b|"
    r"\bhow\s+(?:many|much|old|tall|long|far|high)\b",
    flags=re.IGNORECASE,
)
_FACT_SOURCES = frozenset({"brave", "duckduckgo", "wikipedia"})
_STRONG_COVERAGE = 0.8

_clients: "weakref.WeakKeyDictionary[Any, httpx.AsyncClient]" = weakref.WeakKeyDictionary()


def _get_client() -> httpx.AsyncClient:
    """Reuse one client per event loop so searches skip the connection handshakes."""
    loop = asyncio.get_running_loop()
    client = _clients.get(loop)
    if client is None or getattr(client, "is_closed", False) is True:
        client = httpx.AsyncClient(
            headers={
                "User-Agent": _pick_user_agent(),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            },
            timeout=4.5,
            follow_redirects=True,
            limits=httpx.Limits(max_keepalive_connections=20, keepalive_expiry=90.0),
        )
        _clients[loop] = client
    return client


async def close_discovery_client() -> None:
    """Close the shared client when the service shuts down."""
    client = _clients.pop(asyncio.get_running_loop(), None)
    if client is not None:
        await client.aclose()
    await turso_wiki.close()


def _is_paused(source: str) -> bool:
    return time.monotonic() < _source_paused_until.get(source, 0.0)


def _record_outcome(source: str, found_any: bool) -> None:
    """Pause a source that keeps returning nothing, and clear it once it works again."""
    if found_any:
        _source_failures.pop(source, None)
        _source_paused_until.pop(source, None)
        return
    if source not in _EMPTY_MEANS_BLOCKED:
        return
    _source_failures[source] = _source_failures.get(source, 0) + 1
    if _source_failures[source] >= _FAILURES_BEFORE_PAUSE:
        _source_failures.pop(source, None)
        _source_paused_until[source] = time.monotonic() + settings.BLOCKED_SOURCE_PAUSE_SECONDS
        logger.warning("discovery_source_paused", source=source)


def _is_about(query: str, text: str) -> bool:
    """Return True when a text shares at least half of the question's words."""
    return share_of_question_covered(query, text) >= 0.5


def _is_answered_by(query: str, urls: List[str]) -> bool:
    """Return True when article text already in hand covers a factual question."""
    if not _FACT_QUESTION_RE.search(query):
        return False
    for url in urls[:3]:
        page = get_prefetched_page(url)
        if page and share_of_question_covered(
            query, f"{page['title']} {page['text']}"
        ) >= _STRONG_COVERAGE:
            return True
    return False


def _pick_user_agent() -> str:
    return random.choice(CHROME_USER_AGENTS)


def _strip_question_framing(query: str) -> str:
    """Normalize conversational question queries to extract key search entities."""
    return normalize_search_query(query)


def _duckduckgo_links(html: str) -> List[str]:
    """Read result links from a DuckDuckGo HTML or Lite page."""
    urls: List[str] = []
    for anchor in LexborHTMLParser(html).css("a"):
        href = anchor.attributes.get("href") or ""
        if "uddg=" in href:
            target = urllib.parse.unquote(href.split("uddg=", 1)[1].split("&")[0])
        elif href.startswith("http") and "duckduckgo.com" not in href:
            target = href
        else:
            continue
        if target.startswith("http") and target not in urls:
            urls.append(target)
    return urls


async def _discover_duckduckgo_html(client: httpx.AsyncClient, query: str) -> List[str]:
    """Discover real-time web results via DuckDuckGo HTML, then its Lite page."""
    headers = {"User-Agent": _pick_user_agent()}
    timeout = settings.WEB_SEARCH_TIMEOUT_SECONDS
    try:
        resp = await client.get(
            "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query),
            headers=headers,
            timeout=timeout,
        )
        if resp.status_code == 200:
            urls = _duckduckgo_links(resp.text)
            if urls:
                return urls
    except Exception as exc:
        # A refused or stalled connection means this server is blocked, so do not retry
        logger.warning("discovery_ddg_failed", error=str(exc) or type(exc).__name__)
        return []

    try:
        resp = await client.post(
            "https://lite.duckduckgo.com/lite/",
            data={"q": query},
            headers=headers,
            timeout=timeout,
        )
        if resp.status_code == 200:
            return _duckduckgo_links(resp.text)
    except Exception as exc:
        logger.warning("discovery_ddg_lite_failed", error=str(exc) or type(exc).__name__)
    return []


async def _discover_wikipedia_fulltext(
    client: httpx.AsyncClient, query: str
) -> List[str]:
    """Discover encyclopedic articles, keeping their text for the crawler to reuse."""
    try:
        articles = await search_articles(client, query, user_agent=NEUTRON_BOT_AGENT)
    except Exception as exc:
        logger.warning("discovery_wikipedia_failed", error=str(exc))
        return []
    return [article["url"] for article in articles]


async def _discover_hackernews(client: httpx.AsyncClient, query: str) -> List[str]:
    """Discover programming, tech, and engineering articles via Algolia HN."""
    urls: List[str] = []
    clean_q = _strip_question_framing(query)
    try:
        url = (
            f"https://hn.algolia.com/api/v1/search?query={urllib.parse.quote(clean_q)}"
            f"&tags=story&hitsPerPage=6"
        )
        resp = await client.get(url, timeout=3.5)
        if resp.status_code == 200:
            hits = resp.json().get("hits", [])
            for hit in hits:
                story_url = hit.get("url")
                if story_url and story_url.startswith("http"):
                    urls.append(story_url)
    except Exception as exc:
        logger.warning("discovery_hackernews_failed", error=str(exc))
    return urls


async def _discover_reddit(client: httpx.AsyncClient, query: str) -> List[str]:
    """Discover community discussions and linked references via Reddit search JSON."""
    urls: List[str] = []
    clean_q = _strip_question_framing(query)
    try:
        url = (
            f"https://www.reddit.com/search.json?q={urllib.parse.quote(clean_q)}"
            f"&limit=6&sort=relevance"
        )
        resp = await client.get(
            url, headers={"User-Agent": NEUTRON_BOT_AGENT}, timeout=4.0
        )
        if resp.status_code == 200:
            children = resp.json().get("data", {}).get("children", [])
            for child in children:
                post = child.get("data", {})
                target = post.get("url_overridden_by_dest") or post.get("url")
                if target and target.startswith("http"):
                    urls.append(target)
                elif post.get("permalink"):
                    urls.append(f"https://www.reddit.com{post['permalink']}")
    except Exception as exc:
        logger.debug("discovery_reddit_skipped", error=str(exc))
    return urls


async def _discover_arxiv(client: httpx.AsyncClient, query: str) -> List[str]:
    """Discover scientific and technical preprints via the public arXiv Atom API."""
    urls: List[str] = []
    clean_q = _strip_question_framing(query)
    try:
        url = (
            f"https://export.arxiv.org/api/query?"
            f"search_query=all:{urllib.parse.quote(clean_q)}&start=0&max_results=5"
        )
        resp = await client.get(
            url, headers={"User-Agent": NEUTRON_BOT_AGENT}, timeout=4.5
        )
        if resp.status_code == 200 and resp.text.lstrip().startswith("<"):
            root = ET.fromstring(resp.text)
            ns = {"atom": "http://www.w3.org/2005/Atom"}
            for entry in root.findall("atom:entry", ns):
                id_node = entry.find("atom:id", ns)
                about = " ".join(
                    entry.findtext(f"atom:{field}", "", ns) for field in ("title", "summary")
                )
                if about.strip() and not _is_about(query, about):
                    continue
                if id_node is not None and id_node.text:
                    paper_url = id_node.text.strip().replace("http://", "https://")
                    if paper_url.startswith("https://"):
                        urls.append(paper_url)
    except Exception as exc:
        logger.debug("discovery_arxiv_skipped", error=str(exc))
    return urls


async def _discover_github(client: httpx.AsyncClient, query: str) -> List[str]:
    """Discover open-source repositories and documentation via GitHub Search API."""
    urls: List[str] = []
    clean_q = _strip_question_framing(query)
    try:
        url = (
            f"https://api.github.com/search/repositories?"
            f"q={urllib.parse.quote(clean_q)}&sort=stars&order=desc&per_page=5"
        )
        resp = await client.get(
            url,
            headers={
                "User-Agent": NEUTRON_BOT_AGENT,
                "Accept": "application/vnd.github+json",
            },
            timeout=4.0,
        )
        if resp.status_code == 200:
            for repo in resp.json().get("items", []):
                html_url = repo.get("html_url")
                if html_url and html_url.startswith("http"):
                    urls.append(html_url)
    except Exception as exc:
        logger.debug("discovery_github_skipped", error=str(exc))
    return urls


async def _discover_brave(client: httpx.AsyncClient, query: str) -> List[str]:
    """Optional Brave Search API adapter when BRAVE_SEARCH_API_KEY is configured."""
    if not settings.BRAVE_SEARCH_API_KEY:
        return []
    urls: List[str] = []
    try:
        resp = await client.get(
            "https://api.search.brave.com/res/v1/web/search",
            params={"q": query, "count": 8},
            headers={
                "Accept": "application/json",
                "X-Subscription-Token": settings.BRAVE_SEARCH_API_KEY,
            },
            timeout=4.0,
        )
        if resp.status_code == 200:
            for item in resp.json().get("web", {}).get("results", []):
                target = item.get("url")
                if target and target.startswith("http"):
                    urls.append(target)
    except Exception as exc:
        logger.warning("discovery_brave_failed", error=str(exc))
    return urls


async def _timed_adapter(
    source_name: str,
    coro: Awaitable[List[str]],
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    try:
        urls = await coro
    except Exception as exc:
        logger.warning("discovery_adapter_crashed", source=source_name, error=str(exc))
        urls = []
    elapsed_ms = round((time.perf_counter() - t0) * 1000)
    return {
        "source": source_name,
        "urls": urls,
        "url_count": len(urls),
        "duration_ms": elapsed_ms,
    }


_MODE_ADAPTERS: Dict[str, Set[str]] = {
    "all": {"brave", "duckduckgo", "wikipedia", "hackernews", "reddit", "arxiv", "github"},
    "encyclopedia": {"brave", "wikipedia", "duckduckgo"},
    "papers": {"brave", "arxiv", "wikipedia", "duckduckgo"},
    "code": {"brave", "github", "hackernews", "duckduckgo"},
    "discussions": {"brave", "reddit", "hackernews", "duckduckgo"},
}


def augment_link_query(query: str, mode: str = "all") -> str:
    """Enhance queries with recommendation intent for live web discovery."""
    q = query.strip()
    low = q.lower()
    if q.startswith('"') or q.endswith('"') or len(q.split()) > 7:
        return q
    if any(low.startswith(p) for p in ("how ", "what ", "why ", "when ", "where ", "who ")):
        return q
    if mode == "code" and not any(k in low for k in ("github", "repo", "library", "code")):
        return f"{q} github repository"
    if mode == "papers" and not any(k in low for k in ("arxiv", "paper", "research", "study")):
        return f"{q} research paper arxiv"
    return q


def _select_urls(
    by_source: Dict[str, List[str]],
    *,
    max_urls: int,
    blocked_domains: Set[str],
    include_domains: Optional[Set[str]],
    exclude_domains: Optional[Set[str]],
) -> List[str]:
    """Combine sources into articles already in hand, then a diverse set of pages to fetch."""

    def is_wanted(domain: str) -> bool:
        if exclude_domains and domain in exclude_domains:
            return False
        return not include_domains or domain in include_domains

    ready = [
        url
        for url in by_source.get("wikipedia", [])
        if get_prefetched_page(url) and is_wanted(extract_domain_host(url))
    ]

    seen_urls: Set[str] = set(ready)
    candidates: List[Tuple[str, str]] = []
    for source in ("brave", "duckduckgo", "wikipedia", "hackernews", "arxiv", "github", "reddit"):
        for raw_url in by_source.get(source, []):
            canonical = canonicalize_url(raw_url)
            if not canonical or canonical in seen_urls:
                continue
            if urllib.parse.urlsplit(canonical).path.lower().endswith(IGNORED_EXTENSIONS):
                continue
            domain = extract_domain_host(canonical)
            if domain in blocked_domains or not is_wanted(domain):
                continue
            seen_urls.add(canonical)
            candidates.append((canonical, domain))

    # Pass 1: maximize domain diversity (1 URL per domain)
    per_domain: Dict[str, int] = {}
    selected: List[str] = []
    for canonical, domain in candidates:
        if len(selected) >= max_urls:
            break
        if domain not in per_domain:
            per_domain[domain] = 1
            selected.append(canonical)

    # Pass 2: backfill remaining slots from multi-article knowledge hubs when needed
    for canonical, domain in candidates:
        if len(selected) >= max_urls:
            break
        if canonical in selected or domain not in _MULTI_ARTICLE_DOMAINS:
            continue
        if per_domain[domain] < 2:
            per_domain[domain] += 1
            selected.append(canonical)

    return ready + selected


async def discover_seed_urls_detailed(
    query: str,
    max_urls: int = 12,
    on_source_complete: Optional[Callable[[Dict[str, Any]], Awaitable[None]]] = None,
    mode: str = "all",
    skip_domains: Optional[Set[str]] = None,
    include_domains: Optional[Set[str]] = None,
    exclude_domains: Optional[Set[str]] = None,
) -> Tuple[List[str], List[Dict[str, Any]]]:
    """Run selected discovery adapters concurrently and return diverse URLs + telemetry.

    Slow sources are dropped at a shared deadline once something has been found, and
    factual questions finish early once article text already in hand covers them. Articles whose text arrived with the search results come
    first and do not count toward ``max_urls``, because they need no further download.
    """
    clean_mode = (mode or "all").lower()
    effective_query = augment_link_query(query, mode=mode)
    sources = _MODE_ADAPTERS.get(clean_mode, _MODE_ADAPTERS["all"])
    if clean_mode == "all" and _FACT_QUESTION_RE.search(query):
        sources = sources & _FACT_SOURCES
    if not settings.BRAVE_SEARCH_API_KEY:
        sources = sources - {"brave"}

    adapters: Dict[str, Callable[[], Awaitable[List[str]]]] = {
        "duckduckgo": lambda: _discover_duckduckgo_html(client, effective_query),
        "wikipedia": lambda: _discover_wikipedia_fulltext(client, effective_query),
        "hackernews": lambda: _discover_hackernews(client, effective_query),
        "reddit": lambda: _discover_reddit(client, effective_query),
        "arxiv": lambda: _discover_arxiv(client, effective_query),
        "github": lambda: _discover_github(client, effective_query),
        "brave": lambda: _discover_brave(client, query),
    }
    client = _get_client()
    metrics: List[Dict[str, Any]] = []
    by_source: Dict[str, List[str]] = {}

    async def report(source: str, status: str, url_count: int, duration_ms: int) -> None:
        metric = {
            "source": source,
            "url_count": url_count,
            "duration_ms": duration_ms,
            "status": status,
        }
        metrics.append(metric)
        if on_source_complete is not None:
            await on_source_complete(metric)

    started = time.perf_counter()
    deadline = started + settings.DISCOVERY_DEADLINE_SECONDS
    answered = False
    running: Dict["asyncio.Task[Dict[str, Any]]", str] = {}
    try:
        for source, adapter in adapters.items():
            if source not in sources:
                continue
            if _is_paused(source):
                await report(source, "paused", 0, 0)
                continue
            running[asyncio.create_task(_timed_adapter(source, adapter()))] = source

        while running:
            found_any = any(by_source.values())
            limit = deadline if found_any else started + settings.DISCOVERY_MAX_SECONDS
            remaining = limit - time.perf_counter()
            if remaining <= 0:
                break
            done, _ = await asyncio.wait(
                running, timeout=remaining, return_when=asyncio.FIRST_COMPLETED
            )
            for task in done:
                source = running.pop(task)
                outcome = task.result()
                by_source[source] = outcome["urls"]
                _record_outcome(source, bool(outcome["urls"]))
                await report(
                    source,
                    "ok" if outcome["urls"] else "empty",
                    outcome["url_count"],
                    outcome["duration_ms"],
                )
                if source == "wikipedia" and _is_answered_by(query, outcome["urls"]):
                    answered = True
                    # Our own copy answers long before other sources could add anything
                    has_copy = has_local_wiki() or turso_wiki.is_ready()
                    grace = 0.0 if has_copy else settings.DISCOVERY_GRACE_SECONDS
                    deadline = min(deadline, time.perf_counter() + grace)

        elapsed_ms = round((time.perf_counter() - started) * 1000)
        for source in running.values():
            if not answered:
                _record_outcome(source, False)
            await report(source, "skipped" if answered else "timeout", 0, elapsed_ms)
    finally:
        for task in running:
            task.cancel()
        if running:
            await asyncio.gather(*running, return_exceptions=True)

    urls = _select_urls(
        by_source,
        max_urls=max_urls,
        blocked_domains=set(skip_domains or ()),
        include_domains=include_domains,
        exclude_domains=exclude_domains,
    )
    return urls, metrics


async def discover_seed_urls(
    query: str,
    max_urls: int = 12,
    mode: str = "all",
    skip_domains: Optional[Set[str]] = None,
    include_domains: Optional[Set[str]] = None,
    exclude_domains: Optional[Set[str]] = None,
) -> List[str]:
    """Discover diverse candidate seed URLs across web, encyclopedia, tech, and paper sources."""
    urls, _ = await discover_seed_urls_detailed(
        query,
        max_urls=max_urls,
        mode=mode,
        skip_domains=skip_domains,
        include_domains=include_domains,
        exclude_domains=exclude_domains,
    )
    return urls
