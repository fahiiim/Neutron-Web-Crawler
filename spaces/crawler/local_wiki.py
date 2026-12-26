"""Search a local copy of Wikipedia instead of asking Wikipedia's servers.

The index is built by ``scripts/build_wiki_index.py`` and searched in-process with
Tantivy, a keyword search engine written in Rust. It is optional: without the index or the
``tantivy`` package, the crawler searches Wikipedia over the network as before.
"""

from __future__ import annotations

import asyncio
import os
import re
import threading
from typing import Any, Dict, List, Optional, Tuple

try:
    from .config import settings
    from .logging_utils import get_logger
    from .passages import group_by_document, question_words, rank_passages
except ImportError:
    from config import settings
    from logging_utils import get_logger
    from passages import group_by_document, question_words, rank_passages

logger = get_logger("neutron.local_wiki")

_CANDIDATES = 200
_ARTICLES_READ = 14
_TITLE_BOOST = 1.0
_NAME_BOOST = 2.0
_PROMINENCE_WEIGHT = 0.8

_opened: Dict[str, Any] = {}
_open_lock = threading.Lock()


def create_schema() -> Any:
    """Describe the index. The builder and the search must agree on it."""
    import tantivy

    builder = tantivy.SchemaBuilder()
    builder.add_text_field("title", stored=True, tokenizer_name="en_stem")
    builder.add_text_field("body", stored=True, tokenizer_name="en_stem")
    builder.add_integer_field("prominence", stored=False, fast=True)
    return builder.build()


def _open_index() -> Optional[Any]:
    """Open the index once. Return None when it is not set up."""
    path = os.path.expanduser(settings.LOCAL_WIKI_INDEX or "")
    if not path:
        return None
    with _open_lock:
        if path not in _opened:
            _opened[path] = None
            try:
                import tantivy

                index = tantivy.Index.open(path)
                index.reload()
                _opened[path] = index
                logger.info("local_wiki_opened", articles=index.searcher().num_docs)
            except Exception as exc:
                logger.warning("local_wiki_unavailable", error=str(exc))
        return _opened[path]


def is_available() -> bool:
    """Return True when a local Wikipedia index can be searched."""
    return _open_index() is not None


def _build_query(index: Any, question: str, names: List[str]) -> Optional[Any]:
    """Match any word of the question, preferring titles and whole names."""
    import tantivy

    words = " ".join(re.findall(r"\w+", " ".join(question_words(question))))
    if not words:
        return None
    clauses = [
        (
            tantivy.Occur.Should,
            index.parse_query(words, ["title", "body"], field_boosts={"title": _TITLE_BOOST}),
        )
    ]
    for name in names[:4]:
        phrase = " ".join(re.findall(r"\w+", name))
        if " " in phrase:
            query = index.parse_query(f'"{phrase}"', ["title", "body"])
            clauses.append((tantivy.Occur.Should, tantivy.Query.boost_query(query, _NAME_BOOST)))
    return tantivy.Query.boolean_query(clauses)


def _search(question: str, names: List[str], limit: int) -> List[Dict[str, Any]]:
    index = _open_index()
    if index is None:
        return []
    query = _build_query(index, question, names)
    if query is None:
        return []
    searcher = index.searcher()
    # Not counting every match lets the engine skip articles that cannot rank
    hits = searcher.search(query, _CANDIDATES, count=False).hits
    if not hits:
        return []

    prominence = searcher.fast_field_values("prominence", [address for _, address in hits])
    best = hits[0][0] or 1.0
    ranked: List[Tuple[float, Any]] = []
    for (score, address), known in zip(hits, prominence):
        boost = _PROMINENCE_WEIGHT * (known or 0) / 1000.0
        ranked.append((score / best + boost, address))
    ranked.sort(key=lambda item: -item[0])

    articles: Dict[str, Dict[str, Any]] = {}
    for _, address in ranked:
        document = searcher.doc(address)
        title = document.get_first("title")
        if title not in articles:  # the dataset holds some articles more than once
            articles[title] = {
                "title": title,
                "text": document.get_first("body"),
                "prior": 1.0 / (len(articles) + 1),
            }
        if len(articles) >= _ARTICLES_READ:
            break
    return best_by_passage(question, list(articles.values()), limit)


def best_by_passage(
    question: str, articles: List[Dict[str, Any]], limit: int
) -> List[Dict[str, Any]]:
    """Keep the articles whose own passages answer the question best."""
    if len(articles) <= limit:
        return articles
    order = list(group_by_document(rank_passages(question, articles)))
    order += [index for index in range(len(articles)) if index not in order]
    return [{**articles[index], "prior": 1.0 / (rank + 1)} for rank, index in enumerate(order[:limit])]


async def search_local_articles(
    question: str, names: List[str], *, limit: int = 8
) -> List[Dict[str, Any]]:
    """Return the best articles as ``title``, ``text`` and ``prior``, best first."""
    return await asyncio.to_thread(_search, question, names, limit)
