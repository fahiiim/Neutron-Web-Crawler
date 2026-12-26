"""Storage format of the Wikipedia search database: BM25 scores worked out in advance.

A full-text table has to score every article that matches any word of a question, which on
all of Wikipedia means millions of rows per search. Here each word has one compressed list
of the articles it matters most to, with its BM25 score already in it. A search reads one
row per word and adds the scores up.

Articles are numbered by how well known they are, so a number also tells an article's
prominence, and the most useful articles have the smallest numbers.
"""

from __future__ import annotations

from collections import Counter
from functools import lru_cache
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import xxhash
import zstandard

try:
    from .passages import _IGNORED_WORDS, _stem, fold
except ImportError:
    from passages import _IGNORED_WORDS, _stem, fold

SCHEMA = (
    "CREATE TABLE wiki_meta (name TEXT PRIMARY KEY, value BLOB NOT NULL) WITHOUT ROWID",
    "CREATE TABLE wiki_terms (bucket INTEGER PRIMARY KEY, data BLOB NOT NULL)",
    "CREATE TABLE wiki_titles (block INTEGER PRIMARY KEY, data BLOB NOT NULL)",
    "CREATE TABLE wiki_text (doc INTEGER PRIMARY KEY, data BLOB NOT NULL)",
)
FORMAT_VERSION = 1

BUCKET_BITS = 20
TITLES_PER_BLOCK = 64
SCORE_STEPS = 31  # a word's score in one article is stored as 0 to 31
MAX_WORD_SCORE = 2.2  # the most BM25 can give one word when k1 is 1.2

_TOKEN_RE = re.compile(r"[^\W_]+")
_MAX_TOKEN_CHARS = 40


@lru_cache(maxsize=300_000)
def term_key(token: str) -> int:
    """Hash the stem of a word to 64 bits. Return 0 for words that are not indexed."""
    if len(token) > _MAX_TOKEN_CHARS or token in _IGNORED_WORDS:
        return 0
    if len(token) == 1 and not token.isdigit():
        return 0
    return xxhash.xxh3_64_intdigest(_stem(token).encode("utf-8")) or 1


def term_keys(text: str) -> List[int]:
    """Return the key of every indexed word of a text, in order."""
    return [key for key in map(term_key, _TOKEN_RE.findall(fold(text))) if key]


def count_keys(text: str) -> Dict[int, int]:
    """Count the indexed words of a text. Faster than ``term_keys`` on long texts."""
    counts: Dict[int, int] = {}
    for token, count in Counter(_TOKEN_RE.findall(fold(text))).items():
        key = term_key(token)
        if key:
            counts[key] = counts.get(key, 0) + count
    return counts


def pair_keys(title: str) -> List[int]:
    """Return keys for neighbouring title words, so whole names can be matched."""
    keys = term_keys(title)
    return [pair_key(first, second) for first, second in zip(keys, keys[1:])]


def pair_key(first: int, second: int) -> int:
    """Hash two neighbouring words to one key."""
    return xxhash.xxh3_64_intdigest(f"{first} {second}".encode()) or 1


def bucket_of(key: int) -> int:
    """Return the row that holds a word. Rare words share rows."""
    return key >> (64 - BUCKET_BITS)


def fingerprint_of(key: int) -> int:
    """Return the 32 bits that tell apart the words within one row."""
    return (key >> (32 - BUCKET_BITS)) & 0xFFFFFFFF


@lru_cache(maxsize=1)
def _row_packer() -> Any:
    return zstandard.ZstdCompressor(level=9)


def pack_bucket(
    fingerprints: Any, frequencies: Any, sizes: Any, docs: Any, body: Any, title: Any
) -> bytes:
    """Compress the article lists of the words in one row.

    ``frequencies`` counts the articles with each word, ``sizes`` how many of them are
    listed. The other arrays join all lists; article numbers ascend within each list.
    """
    import numpy as np

    sizes = np.asarray(sizes, dtype="<u4")
    docs = np.asarray(docs, dtype="<u4")
    gaps = np.diff(docs, prepend=np.uint32(0))
    starts = np.concatenate(([0], np.cumsum(sizes[:-1], dtype=np.int64)))
    gaps[starts] = docs[starts]
    planes = gaps.astype("<u4").view(np.uint8).reshape(-1, 4)
    raw = b"".join(
        (
            np.array([len(sizes), len(docs)], dtype="<u4").tobytes(),
            np.asarray(fingerprints, dtype="<u4").tobytes(),
            np.asarray(frequencies, dtype="<u4").tobytes(),
            sizes.tobytes(),
            planes[:, 0].tobytes(),  # bytes of equal weight together compress better
            planes[:, 1].tobytes(),
            planes[:, 2].tobytes(),
            np.asarray(body, dtype=np.uint8).tobytes(),
            np.asarray(title, dtype=np.uint8).tobytes(),
        )
    )
    return _row_packer().compress(raw)


def read_word(data: bytes, fingerprint: int) -> Optional[Tuple[int, Any, Any, Any]]:
    """Return a word's article count, article numbers, body scores and title scores."""
    import numpy as np

    raw = zstandard.ZstdDecompressor().decompress(data)
    words, listed = (int(value) for value in np.frombuffer(raw, "<u4", 2))
    head = np.frombuffer(raw, "<u4", 3 * words, 8).reshape(3, words)
    found = np.flatnonzero(head[0] == fingerprint)
    if not len(found):
        return None
    word = int(found[0])
    start = int(head[2][:word].sum())
    size = int(head[2][word])
    base = 8 + 12 * words + start
    low, middle, high, body, title = (
        np.frombuffer(raw, np.uint8, size, base + listed * plane) for plane in range(5)
    )
    gaps = low.astype(np.int64) | (middle.astype(np.int64) << 8) | (high.astype(np.int64) << 16)
    return int(head[1][word]), np.cumsum(gaps), body, title


def pack_titles(titles: Sequence[str]) -> bytes:
    """Compress one block of titles, in article order."""
    return zstandard.ZstdCompressor(level=19).compress("\n".join(titles).encode("utf-8"))


def read_titles(data: bytes) -> List[str]:
    """Return the titles of one block."""
    return zstandard.ZstdDecompressor().decompress(data).decode("utf-8").split("\n")


class TextCodec:
    """Compress articles with a dictionary of common Wikipedia phrases."""

    def __init__(self, dictionary: bytes, level: int = 9) -> None:
        shared = zstandard.ZstdCompressionDict(dictionary)
        self._packer = zstandard.ZstdCompressor(level=level, dict_data=shared)
        self._reader = zstandard.ZstdDecompressor(dict_data=shared)

    def pack(self, title: str, body: str) -> bytes:
        return self._packer.compress(f"{title}\n{body}".encode("utf-8"))

    def read(self, data: bytes) -> Tuple[str, str]:
        title, _, body = self._reader.decompress(data).decode("utf-8").partition("\n")
        return title, body


def group_by_bucket(keys: Iterable[int]) -> Dict[int, List[int]]:
    """Group word keys by the row that holds them."""
    rows: Dict[int, List[int]] = {}
    for key in keys:
        rows.setdefault(bucket_of(key), []).append(key)
    return rows
