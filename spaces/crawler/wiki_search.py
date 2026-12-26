"""Wikipedia search that returns full article text in the same request.

Wikipedia's search needs every word of a question to appear in an article, so a question
typed as-is usually finds nothing. This module sends two phrasings at once (the names in
the question, and any of its words), merges both result lists, and keeps the article text
that comes back so the crawler does not have to download the pages.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict, deque
import re
import time
from typing import Any, Deque, Dict, List, Optional, Tuple
import urllib.parse
import weakref

import httpx

try:
    from .db_turso import STOP_WORDS
    from .dedup import canonicalize_url
    from .local_wiki import best_by_passage, is_available, search_local_articles
    from .logging_utils import get_logger
    from .passages import share_of_question_covered
    from .turso_wiki import turso_wiki
except ImportError:
    from db_turso import STOP_WORDS
    from dedup import canonicalize_url
    from local_wiki import best_by_passage, is_available, search_local_articles
    from logging_utils import get_logger
    from passages import share_of_question_covered
    from turso_wiki import turso_wiki

logger = get_logger("neutron.wikipedia")

API_URL = "https://en.wikipedia.org/w/api.php"

# Wikimedia allows identified clients 200 requests a minute and three at a time
_MAX_REQUESTS_PER_MINUTE = 180
_MAX_CONCURRENT_REQUESTS = 3
_MAX_QUEUE_SECONDS = 1.5
_DEFAULT_PAUSE_SECONDS = 30.0
_RETRY_DELAY_SECONDS = 0.4

_RESULTS_PER_PHRASING = 5
_MAX_PHRASING_CHARS = 300  # longer searches are rejected
_PAGE_TTL_SECONDS = 60.0
_MAX_STORED_PAGES = 64
_PARAGRAPH_CHARS = 600

_WORD_RE = re.compile(r"[^\W_]+(?:[.'’\-][^\W_]+)*\.?")
_QUOTED_RE = re.compile(r"[\"“”]([^\"“”]{3,80})[\"“”]")
_SENTENCE_BREAK_RE = re.compile(r"(?<=[.!?])\s+(?=[\"“'(\[]?[A-Z0-9])")

_NAME_CONNECTORS = frozenset(
    "of the de la le van von and & for du del di da al el bin ibn y e in at on a".split()
)
_QUESTION_FILLER = frozenset(
    """name full exact many much year day month date first last type kind called known title
    number according specific given following time""".split()
)

# The local copy is a snapshot, so questions about the present also go to Wikipedia itself
_ABOUT_NOW_RE = re.compile(
    r"\b(?:latest|current|currently|now|today|newest|recent|recently|this (?:week|month|year))\b|"
    r"^who(?:'s| is) (?:the )?|\b202[5-9]\b",
    flags=re.IGNORECASE,
)
_LOCAL_COVERAGE = 0.6

_ARTICLES_READ = 14
_MAX_MISSING_TEXTS = 8  # full articles are large, so only the best ranked are fetched
_MISSING_TEXT_SECONDS = 2.0

_pages: "OrderedDict[str, Tuple[float, Dict[str, Any]]]" = OrderedDict()
_request_times: Deque[float] = deque()
_paused_until = 0.0
_slots: "weakref.WeakKeyDictionary[Any, asyncio.Semaphore]" = weakref.WeakKeyDictionary()


def _split_names(question: str) -> Tuple[List[str], List[str]]:
    """Return quoted titles and capitalised names found in a question."""
    tokens = _WORD_RE.findall(question)
    groups: List[List[str]] = []
    current: List[str] = []
    for index, token in enumerate(tokens):
        capitalised = token[:1].isupper() or token[:1].isdigit()
        next_is_name = index + 1 < len(tokens) and tokens[index + 1][:1].isupper()
        if capitalised and not (index == 0 and token.lower() in STOP_WORDS):
            current.append(token)
        elif current and token.lower() in _NAME_CONNECTORS and next_is_name:
            current.append(token)
        elif current:
            groups.append(current)
            current = []
    if current:
        groups.append(current)

    names: List[str] = []
    for group in groups:
        while group and group[0].lower() in STOP_WORDS:
            group = group[1:]
        while group and group[-1].lower() in _NAME_CONNECTORS:
            group = group[:-1]
        if group:
            names.append(" ".join(group).rstrip("."))
    return _QUOTED_RE.findall(question), names


def build_phrasings(question: str) -> List[str]:
    """Turn a question into the search phrasings worth sending, most precise first."""
    quoted, names = _split_names(question)
    words: Dict[str, str] = {}
    for token in _WORD_RE.findall(question):
        token = token.rstrip(".")
        if token.lower() not in STOP_WORDS and token.lower() not in _QUESTION_FILLER:
            words.setdefault(token.lower(), token)
    content = list(words.values())
    if not content:
        return [question.strip()[:_MAX_PHRASING_CHARS]] if question.strip() else []

    by_name = _join_within_limit(quoted[:1] + names[:3] or content[:4], " ")
    full_names = [f'"{name}"' for name in names if " " in name][:4]
    any_word = _join_within_limit(full_names + content[:14], " OR ")
    return [phrasing for phrasing in dict.fromkeys([by_name, any_word]) if phrasing]


def _join_within_limit(parts: List[str], separator: str) -> str:
    """Join search terms, leaving out any that would make the search too long."""
    joined = ""
    for part in parts:
        candidate = f"{joined}{separator}{part}" if joined else part
        if len(candidate) <= _MAX_PHRASING_CHARS:
            joined = candidate
    return joined


def _article_text(source: Dict[str, Any]) -> str:
    """Lay out article text in readable paragraphs, followed by its tables."""
    paragraphs: List[str] = []
    current = ""
    for sentence in _SENTENCE_BREAK_RE.split(" ".join(str(source.get("text") or "").split())):
        if current and len(current) + len(sentence) > _PARAGRAPH_CHARS:
            paragraphs.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        paragraphs.append(current)

    tables = [" ".join(str(block).split()) for block in source.get("auxiliary_text") or []]
    tables = [block for block in tables if block]
    if tables:
        paragraphs.append("## Tables and facts")
        paragraphs.extend(tables)
    return "\n\n".join(paragraphs)


def _article_url(title: str) -> str:
    raw = "https://en.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))
    return canonicalize_url(raw) or raw


def _parse_response(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Read ranked articles from a search response, with text when it is included."""
    query = payload.get("query") or {}
    pages = query.get("pages")
    if not pages:
        return [{"title": hit["title"], "text": ""} for hit in query.get("search") or []]
    if isinstance(pages, dict):
        pages = list(pages.values())
    articles: List[Dict[str, Any]] = []
    for page in sorted(pages, key=lambda item: item.get("index", 1_000)):
        documents = page.get("cirrusdoc") or [{}]
        text = _article_text(documents[0].get("source") or {})
        articles.append({"title": str(page.get("title") or ""), "text": text})
    return [article for article in articles if article["title"]]


def _may_send_request() -> bool:
    """Stay inside Wikimedia's published limits instead of waiting to be refused."""
    now = time.monotonic()
    while _request_times and now - _request_times[0] > 60.0:
        _request_times.popleft()
    return now >= _paused_until and len(_request_times) < _MAX_REQUESTS_PER_MINUTE


class SearchRefused(Exception):
    """Wikipedia declined a search without asking for a longer pause."""


async def _search_with_retry(
    client: httpx.AsyncClient, phrasing: str, *, user_agent: str, timeout: float
) -> List[Dict[str, Any]]:
    """Search once more after a brief refusal, which is common when Wikipedia is busy."""
    try:
        return await _search_once(client, phrasing, user_agent=user_agent, timeout=timeout)
    except SearchRefused as exc:
        logger.info("wikipedia_search_retried", reason=str(exc))
    await asyncio.sleep(_RETRY_DELAY_SECONDS)
    return await _search_once(client, phrasing, user_agent=user_agent, timeout=timeout)


async def _search_once(
    client: httpx.AsyncClient, phrasing: str, *, user_agent: str, timeout: float
) -> List[Dict[str, Any]]:
    selection = {
        "generator": "search",
        "gsrsearch": phrasing,
        "gsrlimit": str(_RESULTS_PER_PHRASING),
        "gsrnamespace": "0",
    }
    return await _request_articles(client, selection, user_agent=user_agent, timeout=timeout)


async def _request_articles(
    client: httpx.AsyncClient, selection: Dict[str, str], *, user_agent: str, timeout: float
) -> List[Dict[str, Any]]:
    """Ask Wikipedia for the text of articles chosen by a search or by their titles."""
    global _paused_until
    slots = _slots.setdefault(
        asyncio.get_running_loop(), asyncio.Semaphore(_MAX_CONCURRENT_REQUESTS)
    )
    try:
        await asyncio.wait_for(slots.acquire(), _MAX_QUEUE_SECONDS)
    except asyncio.TimeoutError:
        logger.info("wikipedia_request_skipped_while_busy")
        return []
    try:
        if not _may_send_request():
            logger.info("wikipedia_request_skipped_for_rate_limit")
            return []
        _request_times.append(time.monotonic())
        response = await client.get(
            API_URL,
            params={
                "action": "query",
                "format": "json",
                "formatversion": "2",
                **selection,
                "prop": "cirrusdoc",
                "cdincludes": "title|text|auxiliary_text",
            },
            headers={"User-Agent": user_agent, "Accept-Encoding": "gzip"},
            timeout=timeout,
        )
    finally:
        slots.release()

    if response.status_code == 429:
        try:
            pause = float(response.headers.get("retry-after") or _DEFAULT_PAUSE_SECONDS)
        except ValueError:
            pause = _DEFAULT_PAUSE_SECONDS
        _paused_until = time.monotonic() + pause
        logger.warning("wikipedia_rate_limited", pause_seconds=pause)
        return []
    if response.status_code != 200:
        raise SearchRefused(f"status {response.status_code}")
    payload = response.json()
    if "error" in payload:  # refusals can also arrive with status 200
        raise SearchRefused(str(payload["error"].get("code") or "error"))
    return _parse_response(payload)


def _merge(result_lists: List[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Merge ranked lists, favouring articles that rank well in several of them."""
    scores: Dict[str, float] = {}
    articles: Dict[str, Dict[str, Any]] = {}
    for results in result_lists:
        for rank, article in enumerate(results):
            title = article["title"]
            scores[title] = scores.get(title, 0.0) + 1.0 / (rank + 2)
            if title not in articles or not articles[title]["text"]:
                articles[title] = article
    best = max(scores.values(), default=1.0)
    ordered = sorted(scores, key=lambda title: -scores[title])
    return [{**articles[title], "prior": round(scores[title] / best, 4)} for title in ordered]


async def _search_turso(
    client: httpx.AsyncClient, question: str, *, user_agent: str, limit: int
) -> List[Dict[str, Any]]:
    """Find articles in the Wikipedia database, and fetch any text it does not hold."""
    try:
        articles = await turso_wiki.search(question, limit=_ARTICLES_READ)
    except Exception as exc:
        logger.warning("turso_wiki_search_failed", error=str(exc) or type(exc).__name__)
        return []
    missing = [item["title"] for item in articles if not item["text"]][:_MAX_MISSING_TEXTS]
    if missing:
        selection = {"titles": "|".join(missing), "redirects": "1"}
        try:
            fetched = await _request_articles(
                client, selection, user_agent=user_agent, timeout=_MISSING_TEXT_SECONDS
            )
        except Exception as exc:
            logger.info("wikipedia_text_not_fetched", error=str(exc) or type(exc).__name__)
            fetched = []
        texts = {item["title"]: item["text"] for item in fetched}
        for item in articles:
            item["text"] = item["text"] or texts.get(item["title"], "")
    articles = [item for item in articles if item["text"]]
    return await asyncio.to_thread(best_by_passage, question, articles, limit)


async def search_articles(
    client: httpx.AsyncClient,
    question: str,
    *,
    user_agent: str,
    limit: int = 8,
    timeout: float = 5.5,
) -> List[Dict[str, Any]]:
    """Search Wikipedia and return articles as ``url``, ``title``, ``text`` and ``prior``.

    A local index or the Turso copy answers first when there is one. Wikipedia's own search
    is asked only when there is neither, or the copy is out of date for the question or does
    not cover it.
    """
    local: List[Dict[str, Any]] = []
    if is_available():
        quoted, names = _split_names(question)
        local = await search_local_articles(question, quoted + names, limit=limit)
    elif turso_wiki.is_configured():
        local = await _search_turso(client, question, user_agent=user_agent, limit=limit)
    if local:
        covered = any(
            share_of_question_covered(question, f"{item['title']} {item['text']}")
            >= _LOCAL_COVERAGE
            for item in local[:3]
        )
        if covered and not _ABOUT_NOW_RE.search(question.strip()):
            return _keep(local)

    outcomes = await asyncio.gather(
        *(
            _search_with_retry(client, phrasing, user_agent=user_agent, timeout=timeout)
            for phrasing in build_phrasings(question)
        ),
        return_exceptions=True,
    )
    results: List[List[Dict[str, Any]]] = []
    for outcome in outcomes:
        if isinstance(outcome, BaseException):
            logger.warning("wikipedia_search_failed", error=str(outcome) or type(outcome).__name__)
        else:
            results.append(outcome)

    # Live text wins over the local copy of the same article
    merged = _merge(results)
    found = {article["title"] for article in merged}
    return _keep((merged + [item for item in local if item["title"] not in found])[:limit])


def _keep(articles: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Add links, and hold the text so the crawler does not download the pages."""
    for article in articles:
        article["url"] = _article_url(article["title"])
        if article["text"]:
            _store_page(article)
    return articles


def _store_page(article: Dict[str, Any]) -> None:
    _pages[article["url"]] = (time.monotonic() + _PAGE_TTL_SECONDS, article)
    _pages.move_to_end(article["url"])
    while len(_pages) > _MAX_STORED_PAGES:
        _pages.popitem(last=False)


def get_prefetched_page(url: str) -> Optional[Dict[str, Any]]:
    """Return article text that already arrived with search results, if still fresh."""
    entry = _pages.get(url)
    if entry is None:
        return None
    expires_at, article = entry
    if time.monotonic() >= expires_at:
        _pages.pop(url, None)
        return None
    return article
