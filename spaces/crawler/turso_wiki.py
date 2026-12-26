"""Search all of Wikipedia with BM25 from a Turso database, in two short reads.

The first read fetches one row for each word of the question and adds up the BM25 scores
stored in them. The second fetches the text of the best articles. The database is built by
``scripts/build_turso_wiki.py``; ``wiki_store`` describes its format.
"""

from __future__ import annotations

import asyncio
import math
import time
from typing import Any, Dict, List, Optional, Tuple

import libsql_client

try:
    from . import wiki_store as store
    from .config import settings
    from .logging_utils import get_logger
    from .passages import question_words
except ImportError:
    import wiki_store as store
    from config import settings
    from logging_utils import get_logger
    from passages import question_words

logger = get_logger("neutron.turso_wiki")

_MAX_WORDS = 12
_MAX_PAIRS = 6
_TITLE_WEIGHT = 1.5
_PAIR_WEIGHT = 1.0
_PROMINENCE_WEIGHT = 0.8
_RETRY_SECONDS = 300.0


class TursoWiki:
    """One Wikipedia search database."""

    def __init__(self) -> None:
        self._client: Any = None
        self._meta: Dict[str, Any] = {}
        self._opening: Optional[asyncio.Lock] = None
        self._failed_at = float("-inf")

    @staticmethod
    def _address() -> Tuple[str, str]:
        """Return the database to use: a separate one, or the crawler's own."""
        if (settings.WIKI_DATABASE_URL or "").strip():
            return settings.WIKI_DATABASE_URL.strip(), settings.WIKI_AUTH_TOKEN.strip()
        return (settings.TURSO_DATABASE_URL or "").strip(), settings.TURSO_AUTH_TOKEN.strip()

    def is_configured(self) -> bool:
        """Return True when there is a database that may hold Wikipedia."""
        address, token = self._address()
        return bool(address) and "placeholder" not in token

    def is_ready(self) -> bool:
        """Return True once Wikipedia has been found in the database."""
        return bool(self._meta)

    async def _open(self) -> bool:
        """Connect and read the small tables every search needs, once."""
        if self._meta:
            return True
        if not self.is_configured() or time.monotonic() - self._failed_at < _RETRY_SECONDS:
            return False
        self._opening = self._opening or asyncio.Lock()
        async with self._opening:
            if self._meta:
                return True
            import numpy as np

            try:
                address, token = self._address()
                self._client = libsql_client.create_client(
                    url=address.replace("libsql://", "https://", 1), auth_token=token or None
                )
                rows = (await self._client.execute("SELECT name, value FROM wiki_meta")).rows
                saved = {row[0]: bytes(row[1]) for row in rows}
                if int(saved["version"]) != store.FORMAT_VERSION:
                    raise ValueError(f"unknown format {saved['version']!r}")
                self._meta = {
                    "articles": int(saved["articles"]),
                    "articles_with_text": int(saved["articles_with_text"]),
                    "levels": np.frombuffer(saved["levels"], "<u4"),
                    "codec": store.TextCodec(saved["dictionary"]),
                }
            except Exception as exc:
                self._failed_at = time.monotonic()
                logger.info("turso_wiki_unavailable", error=str(exc) or type(exc).__name__)
                await self.close()
                return False
        return True

    async def close(self) -> None:
        """Close the connection."""
        client, self._client, self._meta = self._client, None, {}
        if client is not None:
            await client.close()

    async def search(self, question: str, *, limit: int) -> List[Dict[str, Any]]:
        """Return the best articles as ``title`` and ``text``, best first.

        ``text`` is empty for articles whose text is not in the database.
        """
        words, pairs = _question_keys(question)
        if not words or not await self._open():
            return []
        rows = store.group_by_bucket({**words, **pairs})
        marks = ",".join("?" * len(rows))
        found = await self._client.execute(
            f"SELECT bucket, data FROM wiki_terms WHERE bucket IN ({marks})", list(rows)
        )
        best = await asyncio.to_thread(
            self._rank, {**words, **pairs}, rows, [(row[0], row[1]) for row in found.rows], limit
        )
        return await self._read_articles(best)

    def _rank(
        self,
        weights: Dict[int, float],
        rows: Dict[int, List[int]],
        found: List[Tuple[int, bytes]],
        limit: int,
    ) -> List[int]:
        """Add up the stored scores and return the numbers of the best articles."""
        import numpy as np

        total = self._meta["articles"]
        docs, scores = [], []
        for bucket, data in found:
            for key in rows[int(bucket)]:
                word = store.read_word(bytes(data), store.fingerprint_of(key))
                if word is None:
                    continue
                frequency, listed, body, title = word
                rarity = math.log(1.0 + (total - frequency + 0.5) / (frequency + 0.5))
                docs.append(listed)
                scores.append(weights[key] * rarity * (body + _TITLE_WEIGHT * title.astype("f4")))
        if not docs:
            return []
        every, position = np.unique(np.concatenate(docs), return_inverse=True)
        summed = np.bincount(position, weights=np.concatenate(scores))
        # Article numbers run from best to least known
        prominence = 1.0 - np.searchsorted(self._meta["levels"], every, side="right") / 1000.0
        final = summed / summed.max() + _PROMINENCE_WEIGHT * prominence
        return [int(every[index]) for index in np.argsort(-final, kind="stable")[:limit]]

    async def _read_articles(self, best: List[int]) -> List[Dict[str, Any]]:
        """Fetch the chosen articles, and only the titles of those stored without text."""
        if not best:
            return []
        stored = [doc for doc in best if doc < self._meta["articles_with_text"]]
        others = sorted({doc // store.TITLES_PER_BLOCK for doc in best if doc not in set(stored)})
        statements = [
            libsql_client.Statement(
                f"SELECT {number}, data FROM {table} WHERE {number} IN ({','.join('?' * len(ids))})",
                ids,
            )
            for table, number, ids in (("wiki_text", "doc", stored), ("wiki_titles", "block", others))
            if ids
        ]
        results = await self._client.batch(statements)
        articles: Dict[int, Tuple[str, str]] = {}
        if stored:
            for row in results[0].rows:
                articles[int(row[0])] = self._meta["codec"].read(bytes(row[1]))
        if others:
            blocks = {int(row[0]): store.read_titles(bytes(row[1])) for row in results[-1].rows}
            for doc in best:
                names = blocks.get(doc // store.TITLES_PER_BLOCK)
                if doc not in articles and names:
                    articles[doc] = (names[doc % store.TITLES_PER_BLOCK], "")
        return [
            {"title": articles[doc][0], "text": articles[doc][1]} for doc in best if doc in articles
        ]


def _question_keys(question: str) -> Tuple[Dict[int, float], Dict[int, float]]:
    """Return the weight of each word to look up, and of each pair of neighbouring words."""
    keys = store.term_keys(" ".join(question_words(question)))
    words = {key: 1.0 for key in list(dict.fromkeys(keys))[:_MAX_WORDS]}
    in_order = store.term_keys(question)
    pairs = dict.fromkeys(
        store.pair_key(first, second)
        for first, second in zip(in_order, in_order[1:])
        if first in words and second in words
    )
    return words, {key: _PAIR_WEIGHT for key in list(pairs)[:_MAX_PAIRS]}


turso_wiki = TursoWiki()
