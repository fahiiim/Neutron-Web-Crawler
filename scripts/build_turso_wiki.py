"""Build a Wikipedia search database small enough for Turso.

Needs the articles fetched by ``scripts/build_wiki_index.py download``, then:

    python scripts/build_turso_wiki.py prepare            # read and score every article
    python scripts/build_turso_wiki.py index              # one compressed list per word
    python scripts/build_turso_wiki.py export --max-gb 4.2 --out wiki.db
    python scripts/build_turso_wiki.py check              # reads only: size, speed, row counts
    python scripts/build_turso_wiki.py upload --out wiki.db

``check`` and ``upload`` use WIKI_DATABASE_URL and WIKI_AUTH_TOKEN, or TURSO_DATABASE_URL and
TURSO_AUTH_TOKEN when those are empty. The tables all start with ``wiki_`` and no other table
is touched. The workflow ``wiki_database.yml`` runs every step on GitHub.

``prepare`` can be stopped and resumed. The word lists always cover every article; the
text of the best known articles fills whatever space is left. The crawler fetches the text
of the other articles from Wikipedia when a search needs it.
"""

from __future__ import annotations

import argparse
from array import array
import base64
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import random
import shutil
import sqlite3
import sys
import time
from typing import Any, Dict, Iterator, List, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.build_wiki_index import DEFAULT_DATA_DIR, _prominence, clean_article  # noqa: E402
from spaces.crawler import wiki_store as store  # noqa: E402

PARTITIONS = 128
K1, B = 1.2, 0.75
AVERAGE_TITLE_WORDS = 2.5
TITLE_WEIGHT_FOR_CUT = 1.5
BATCH = 500
DICTIONARY_BYTES = 112_640

_worker: Dict[str, Any] = {}


def _parts(data_dir: Path) -> List[Path]:
    return sorted((data_dir / "parts").glob("*.parquet"))


def _batches(part: Path, columns: List[str]) -> Iterator[Any]:
    import pyarrow.parquet as pq

    return pq.ParquetFile(part).iter_batches(batch_size=BATCH, columns=columns)


# ---------------------------------------------------------------- numbering the articles


def _survey(part: Path) -> Tuple[Any, Any, Any]:
    """Read what is needed to number the articles of one file."""
    import numpy as np
    import xxhash

    names, known, sizes = array("Q"), array("H"), array("I")
    for batch in _batches(part, ["title", "wikidata_id", "bytes_html"]):
        for title, entity, size in zip(*(batch.column(i).to_pylist() for i in range(3))):
            names.append(xxhash.xxh3_64_intdigest((title or "").strip().encode("utf-8")))
            known.append(_prominence(entity, size))
            sizes.append(int(size or 0))
    return np.array(names, "u8"), np.array(known, "u2"), np.array(sizes, "u4")


def number_articles(data_dir: Path, work: Path, workers: int) -> None:
    """Number articles from best to least known, giving repeated ones no number."""
    import numpy as np

    with ProcessPoolExecutor(workers) as pool:
        surveys = list(pool.map(_survey, _parts(data_dir)))
    names, known, sizes = (np.concatenate([item[i] for item in surveys]) for i in range(3))
    order = np.lexsort((names, -sizes.astype("i8"), -known.astype("i4")))
    _, first = np.unique(names[order], return_index=True)
    kept = order[np.sort(first)]
    numbers = np.full(len(names), -1, "i4")
    numbers[kept] = np.arange(len(kept))
    start = 0
    for index, item in enumerate(surveys):
        np.save(work / f"numbers-{index:03d}.npy", numbers[start : start + len(item[0])])
        start += len(item[0])

    # How well known article N is, kept as the last number at each level from 1000 to 0
    levels = np.searchsorted(-known[kept].astype("i4"), -np.arange(1000, -1, -1), side="right")
    np.save(work / "levels.npy", levels.astype("<u4"))
    (work / "articles.json").write_text(json.dumps({"articles": len(kept)}))
    print(f"{len(kept):,} articles, {len(names) - len(kept):,} repeats dropped", flush=True)


def sample_articles(data_dir: Path, work: Path) -> None:
    """Measure the average length and collect common phrases for text compression."""
    import zstandard

    lengths, texts = [], []
    parts = _parts(data_dir)
    for part in random.Random(3).sample(parts, min(12, len(parts))):
        for row in next(_batches(part, ["title", "text", "infoboxes"])).to_pylist():
            body = clean_article(row["title"] or "", row["text"], row["infoboxes"])
            lengths.append(len(store.term_keys(body)))
            texts.append(body.encode("utf-8")[:20_000])
    dictionary = zstandard.train_dictionary(DICTIONARY_BYTES, texts)
    (work / "dictionary").write_bytes(dictionary.as_bytes())
    (work / "average.json").write_text(json.dumps({"words": sum(lengths) / len(lengths)}))
    print(f"average article: {sum(lengths) / len(lengths):.0f} indexed words", flush=True)


# ------------------------------------------------------------------- scoring every article


def _load_worker(work: Path) -> None:
    _worker["average"] = json.loads((work / "average.json").read_text())["words"]
    _worker["codec"] = store.TextCodec((work / "dictionary").read_bytes())


def _steps(count: Any, length: Any, average: float) -> Any:
    """Return the BM25 score of a word count, rounded to the stored steps."""
    import numpy as np

    score = count * (K1 + 1) / (count + K1 * (1 - B + B * length / average))
    steps = np.rint(score * store.SCORE_STEPS / store.MAX_WORD_SCORE)
    return np.where(count > 0, np.clip(steps, 1, store.SCORE_STEPS), 0).astype("u1")


def _prepare_part(job: Tuple[int, Path, Path]) -> Tuple[int, int]:
    """Score the words of one file's articles and compress their text."""
    import numpy as np

    index, part, work = job
    done = work / f"done-{index:03d}"
    if done.exists():
        return 0, 0
    if not _worker:
        _load_worker(work)
    codec, average = _worker["codec"], _worker["average"]
    numbers = np.load(work / f"numbers-{index:03d}.npy")

    # One entry for each word of each article, then one for each article
    keys, counts, in_title = array("Q"), array("H"), array("B")
    docs, different, lengths, title_lengths = (array("I") for _ in range(4))
    text_sizes, titles = array("I"), []
    row = -1
    with open(work / f"text-{index:03d}.tmp", "wb") as texts:
        for batch in _batches(part, ["title", "text", "infoboxes"]):
            for item in batch.to_pylist():
                row += 1
                doc = int(numbers[row])
                title = " ".join((item["title"] or "").split())
                if doc < 0 or not title:
                    continue
                body = clean_article(title, item["text"], item["infoboxes"])
                packed = codec.pack(title, body)
                texts.write(packed)
                text_sizes.append(len(packed))
                titles.append(title)

                counted = store.count_keys(body)
                title_words = store.term_keys(title)
                titled = Counter(title_words + store.pair_keys(title))
                every = list(counted.keys() | titled.keys())
                keys.extend(every)
                counts.extend([min(counted.get(key, 0), 65_535) for key in every])
                in_title.extend([min(titled[key], 255) for key in every])
                docs.append(doc)
                different.append(len(every))
                lengths.append(sum(counted.values()))
                title_lengths.append(len(title_words))

    key = np.frombuffer(keys, "u8")
    partition = (key >> np.uint64(64 - PARTITIONS.bit_length() + 1)).astype("u1")
    order = np.argsort(partition, kind="stable").astype("u4")
    ends = np.searchsorted(partition[order], np.arange(PARTITIONS), side="right")
    each = np.frombuffer(different, "u4")

    def per_word(values: Any, kind: str = "f4") -> Any:
        return np.repeat(np.frombuffer(values, "u4").astype(kind), each)

    with open(work / f"words-{index:03d}.tmp", "wb") as out:
        out.write(key[order].tobytes())
        out.write(per_word(docs, "u4")[order].tobytes())
        score = _steps(np.frombuffer(counts, "u2").astype("f4"), per_word(lengths), average)
        out.write(score[order].tobytes())
        score = _steps(
            np.frombuffer(in_title, "u1").astype("f4"), per_word(title_lengths), AVERAGE_TITLE_WORDS
        )
        out.write(score[order].tobytes())
    np.save(work / f"ends-{index:03d}.npy", ends)
    np.savez(work / f"text-{index:03d}.npz", docs=np.array(docs), sizes=np.array(text_sizes))
    (work / f"titles-{index:03d}.txt").write_text("\n".join(titles), encoding="utf-8")
    os.replace(work / f"text-{index:03d}.tmp", work / f"text-{index:03d}.bin")
    os.replace(work / f"words-{index:03d}.tmp", work / f"words-{index:03d}.bin")
    done.touch()
    return len(titles), len(key)


def prepare(data_dir: Path, work: Path, workers: int) -> None:
    """Score every article, continuing where an earlier run stopped."""
    work.mkdir(parents=True, exist_ok=True)
    if not (work / "articles.json").exists():
        number_articles(data_dir, work, workers)
    if not (work / "average.json").exists():
        sample_articles(data_dir, work)
    jobs = [(index, part, work) for index, part in enumerate(_parts(data_dir))]
    started, articles, words = time.monotonic(), 0, 0
    with ProcessPoolExecutor(workers) as pool:
        for count, (found, scored) in enumerate(pool.map(_prepare_part, jobs), 1):
            articles, words = articles + found, words + scored
            if count % 10 == 0 or count == len(jobs):
                minutes = (time.monotonic() - started) / 60
                print(
                    f"{count}/{len(jobs)} files, {articles:,} articles, "
                    f"{words / 1e6:,.0f}M word scores, {minutes:.1f} min",
                    flush=True,
                )
    print("Prepare complete.", flush=True)


# ------------------------------------------------------------------- one list for each word


def _read_partition(work: Path, partition: int) -> List[Any]:
    """Collect one slice of the words from every file."""
    import numpy as np

    pieces: List[List[Any]] = [[], [], [], []]
    for path in sorted(work.glob("words-*.bin")):
        ends = np.load(work / path.name.replace("words", "ends").replace(".bin", ".npy"))
        begin, end, total = int(ends[partition - 1]) if partition else 0, int(ends[partition]), int(ends[-1])
        offset = 0
        for pile, dtype in zip(pieces, ("u8", "u4", "u1", "u1")):
            width = np.dtype(dtype).itemsize
            pile.append(np.fromfile(path, dtype, end - begin, offset=offset + begin * width))
            offset += total * width
    return [np.concatenate(pile) for pile in pieces]


def _run_starts(values: Any) -> Any:
    """Return where each run of equal values starts in a sorted array."""
    import numpy as np

    changed = np.ones(len(values), bool)
    changed[1:] = values[1:] != values[:-1]
    return np.flatnonzero(changed)


def _index_partition(job: Tuple[int, Path, int]) -> Tuple[int, int, int]:
    """Sort one slice by word, keep the best articles of each, and compress the rows."""
    import numpy as np

    partition, work, longest = job
    target = work / f"rows-{partition:03d}.db"
    if target.exists():
        return 0, 0, 0
    key, doc, body, title = _read_partition(work, partition)
    order = np.lexsort((doc, key))
    key, doc, body, title = key[order], doc[order], body[order], title[order]
    del order
    starts = _run_starts(key)
    frequency = np.diff(np.concatenate((starts, [len(key)])))
    words = key[starts]

    keep = np.ones(len(key), bool)
    for index in np.flatnonzero(frequency > longest):
        span = slice(starts[index], starts[index] + frequency[index])
        value = body[span] + TITLE_WEIGHT_FOR_CUT * title[span]
        # Equal scores go to the better known article, which has the smaller number
        best = np.argsort(-value, kind="stable")[:longest]
        chosen = np.zeros(frequency[index], bool)
        chosen[best] = True
        keep[span] = chosen
    doc, body, title = doc[keep], body[keep], title[keep]
    size = np.minimum(frequency, longest)
    ends = np.concatenate(([0], np.cumsum(size)))

    buckets = (words >> np.uint64(64 - store.BUCKET_BITS)).astype("i8")
    prints = ((words >> np.uint64(32 - store.BUCKET_BITS)) & np.uint64(0xFFFFFFFF)).astype("u4")
    first = _run_starts(buckets)
    last = np.append(first, len(buckets))[1:]

    def rows() -> Iterator[Tuple[int, bytes]]:
        for begin, end in zip(first, last):
            span = slice(ends[begin], ends[end])
            yield (
                int(buckets[begin]),
                store.pack_bucket(
                    prints[begin:end], frequency[begin:end], size[begin:end],
                    doc[span], body[span], title[span],
                ),
            )

    unfinished = target.with_suffix(".tmp")
    unfinished.unlink(missing_ok=True)
    database = sqlite3.connect(unfinished)
    database.execute("PRAGMA synchronous=OFF")
    database.execute("CREATE TABLE wiki_terms (bucket INTEGER PRIMARY KEY, data BLOB NOT NULL)")
    database.executemany("INSERT INTO wiki_terms VALUES (?, ?)", rows())
    database.commit()
    database.close()
    os.replace(unfinished, target)
    return len(words), len(doc), target.stat().st_size


def index_words(work: Path, workers: int, longest: int) -> None:
    """Turn the scored words into one compressed list for each word."""
    jobs = [(partition, work, longest) for partition in range(PARTITIONS)]
    started, words, listed, size = time.monotonic(), 0, 0, 0
    with ProcessPoolExecutor(workers) as pool:
        for count, (found, kept, stored) in enumerate(pool.map(_index_partition, jobs), 1):
            words, listed, size = words + found, listed + kept, size + stored
            if count % 16 == 0:
                minutes = (time.monotonic() - started) / 60
                print(
                    f"{count}/{PARTITIONS}: {words:,} words, {listed / 1e6:,.0f}M listed, "
                    f"{size / 1e9:.2f} GB, {minutes:.1f} min",
                    flush=True,
                )
    print("Index complete.", flush=True)


# --------------------------------------------------------------------- the finished database


def export(work: Path, out: Path, max_gb: float) -> None:
    """Write the database: every word list and title, then text while there is room."""
    import numpy as np

    limit = int(max_gb * 1e9)
    unfinished = out.with_name(out.name + ".tmp")
    unfinished.unlink(missing_ok=True)
    database = sqlite3.connect(unfinished)
    database.execute("PRAGMA page_size=4096")
    database.execute("PRAGMA synchronous=OFF")
    for statement in store.SCHEMA:
        database.execute(statement)

    for partition in range(PARTITIONS):
        database.execute("ATTACH ? AS slice", (str(work / f"rows-{partition:03d}.db"),))
        database.execute("INSERT INTO wiki_terms SELECT * FROM slice.wiki_terms ORDER BY bucket")
        database.commit()
        database.execute("DETACH slice")

    total = json.loads((work / "articles.json").read_text())["articles"]
    parts = sorted(work.glob("text-*.npz"))
    titles: List[str] = [""] * total
    where = np.zeros((total, 3), "i8")  # file, position and size of each article's text
    for number, path in enumerate(parts):
        with np.load(path) as saved:
            docs, sizes = saved["docs"], saved["sizes"].astype("i8")
        where[docs, 0] = number
        where[docs, 1] = np.concatenate(([0], np.cumsum(sizes[:-1])))
        where[docs, 2] = sizes
        names = path.with_name(path.name.replace("text", "titles")).with_suffix(".txt")
        for doc, title in zip(docs.tolist(), names.read_text(encoding="utf-8").split("\n")):
            titles[doc] = title
    database.executemany(
        "INSERT INTO wiki_titles VALUES (?, ?)",
        (
            (start // store.TITLES_PER_BLOCK, store.pack_titles(titles[start : start + store.TITLES_PER_BLOCK]))
            for start in range(0, total, store.TITLES_PER_BLOCK)
        ),
    )
    del titles
    database.commit()

    files = [open(path.with_suffix(".bin"), "rb") for path in parts]
    written = 0
    for start in range(0, total, 2000):
        if unfinished.stat().st_size + 40_000_000 > limit:
            break
        rows = []
        for doc in range(start, min(start + 2000, total)):
            number, position, size = where[doc]
            files[number].seek(position)
            rows.append((doc, files[number].read(size)))
        database.executemany("INSERT INTO wiki_text VALUES (?, ?)", rows)
        database.commit()
        written = start + len(rows)
    for handle in files:
        handle.close()

    meta = {
        "version": str(store.FORMAT_VERSION).encode(),
        "articles": str(total).encode(),
        "articles_with_text": str(written).encode(),
        "levels": (np.load(work / "levels.npy")).tobytes(),
        "dictionary": (work / "dictionary").read_bytes(),
    }
    database.executemany("INSERT INTO wiki_meta VALUES (?, ?)", meta.items())
    database.commit()
    database.execute("PRAGMA journal_mode=WAL")  # required by Turso's import
    database.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    database.close()
    os.replace(unfinished, out)
    print(
        f"{out}: {out.stat().st_size / 1e9:.2f} GB, every one of {total:,} articles searchable, "
        f"text of the best known {written:,} included"
    )


# -------------------------------------------------------------------------- Turso itself


class Turso:
    """Turso's plain HTTP interface, which also reports how many rows a statement reads."""

    def __init__(self) -> None:
        import httpx

        separate = os.getenv("WIKI_DATABASE_URL")
        url = separate or os.getenv("TURSO_DATABASE_URL") or ""
        token = os.getenv("WIKI_AUTH_TOKEN" if separate else "TURSO_AUTH_TOKEN") or ""
        if not url or not token:
            sys.exit("Set TURSO_DATABASE_URL and TURSO_AUTH_TOKEN first.")
        self._http = httpx.Client(
            base_url=url.replace("libsql://", "https://", 1),
            headers={"Authorization": f"Bearer {token}"},
            timeout=120.0,
        )

    @staticmethod
    def _value(value: Any) -> Dict[str, Any]:
        if isinstance(value, bytes):
            return {"type": "blob", "base64": base64.b64encode(value).decode("ascii")}
        if isinstance(value, int):
            return {"type": "integer", "value": str(value)}
        return {"type": "text", "value": value}

    def run(self, *statements: Tuple[str, List[Any]]) -> List[Dict[str, Any]]:
        """Run statements in order and return Turso's result for each."""
        requests: List[Dict[str, Any]] = [
            {"type": "execute", "stmt": {"sql": sql, "args": [self._value(v) for v in values]}}
            for sql, values in statements
        ]
        response = self._http.post("/v2/pipeline", json={"requests": [*requests, {"type": "close"}]})
        response.raise_for_status()
        results = response.json()["results"][: len(statements)]
        for result in results:
            if result["type"] != "ok":
                raise RuntimeError(result["error"].get("message") or "Turso refused a statement")
        return [result["response"]["result"] for result in results]

    def number(self, sql: str) -> int:
        """Return the single number a query produces, or -1 when it produces none."""
        rows = self.run((sql, []))[0]["rows"]
        return int(rows[0][0]["value"]) if rows and rows[0][0].get("value") is not None else -1

    def size(self) -> int:
        """Return the size of the whole database in bytes."""
        return self.number(
            "SELECT page_count * page_size FROM pragma_page_count(), pragma_page_size()"
        )

    def has_tables(self) -> bool:
        return self.number("SELECT count(*) FROM sqlite_master WHERE name = 'wiki_meta'") > 0


def check(turso: Turso) -> None:
    """Report the database's size and what searches cost, without changing anything."""
    print(f"database size: {turso.size() / 1e6:.1f} MB")
    for table in ("search_index", "page_payloads", "frontier_queue"):
        print(f"  {table}: {turso.number(f'SELECT count(*) FROM {table}'):,} rows")
    times = []
    for _ in range(8):
        started = time.perf_counter()
        turso.run(("SELECT 1", []))
        times.append(time.perf_counter() - started)
    print(f"one round trip: {sorted(times)[len(times) // 2] * 1000:.0f} ms")
    for words in ("history", "history OR world", "history OR world OR science OR city"):
        started = time.perf_counter()
        result = turso.run(
            (
                "SELECT rowid FROM search_fts WHERE search_fts MATCH ? ORDER BY bm25(search_fts) LIMIT 10",
                [words],
            )
        )[0]
        matching = turso.run(("SELECT count(*) FROM search_fts WHERE search_fts MATCH ?", [words]))[0]
        print(
            f"full-text search for {words!r}: {matching['rows'][0][0]['value']} pages match, "
            f"{result.get('rows_read')} rows read, {(time.perf_counter() - started) * 500:.0f} ms"
        )
    if turso.has_tables():
        for table in ("wiki_terms", "wiki_titles", "wiki_text"):
            print(f"  {table}: {turso.number(f'SELECT count(*) FROM {table}'):,} rows")


def upload(turso: Turso, source: Path, max_total_gb: float, batch_mb: float) -> None:
    """Copy the finished database into Turso, continuing where an earlier run stopped.

    The ``version`` entry is written last, so nothing uses a half-finished copy.
    """
    database = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    meta = dict(database.execute("SELECT name, value FROM wiki_meta"))
    build = hashlib.sha256(b"".join(meta[name] for name in sorted(meta))).hexdigest().encode()
    if turso.has_tables():
        rows = turso.run(("SELECT value FROM wiki_meta WHERE name = 'build'", []))[0]["rows"]
        if not rows or base64.b64decode(rows[0][0]["base64"] + "==") != build:
            sys.exit("Turso already holds another build. Drop its wiki_ tables first.")
    else:
        total = turso.size() + source.stat().st_size
        if total > max_total_gb * 1e9:
            sys.exit(f"The database would reach {total / 1e9:.2f} GB, over {max_total_gb} GB.")
        turso.run(
            *((statement, []) for statement in store.SCHEMA),
            ("INSERT INTO wiki_meta VALUES ('build', ?)", [build]),
        )

    started, sent = time.monotonic(), 0
    for table, number in (("wiki_terms", "bucket"), ("wiki_titles", "block"), ("wiki_text", "doc")):
        last = turso.number(f"SELECT max({number}) FROM {table}")
        rows, size, batches = [], 0, 0

        def send() -> None:
            marks = ",".join(["(?,?)"] * len(rows))
            values = [value for row in rows for value in row]
            for attempt in range(6):
                try:
                    # A repeat after a lost reply must not fail on rows that did arrive
                    turso.run((f"INSERT OR REPLACE INTO {table} VALUES {marks}", values))
                    return
                except Exception as exc:
                    if attempt == 5:
                        raise
                    print(f"  retrying after {type(exc).__name__}", flush=True)
                    time.sleep(2**attempt)

        for row in database.execute(
            f"SELECT {number}, data FROM {table} WHERE {number} > ? ORDER BY {number}", (last,)
        ):
            rows.append(row)
            size += len(row[1])
            if size >= batch_mb * 1e6 or len(rows) >= 8000:
                send()
                sent, batches = sent + size, batches + 1
                rows, size = [], 0
                if batches % 50 == 0:
                    minutes = (time.monotonic() - started) / 60
                    print(f"{table}: {sent / 1e9:.2f} GB sent, {minutes:.1f} min", flush=True)
                    if turso.size() > max_total_gb * 1e9:
                        sys.exit("Stopped: the database reached the size limit.")
        if rows:
            send()
            sent += size
        copied = turso.number(f"SELECT count(*) FROM {table}")
        expected = database.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        print(f"{table}: {copied:,} of {expected:,} rows", flush=True)
        if copied != expected:
            sys.exit(f"{table} is incomplete. Run upload again.")
    turso.run(
        *(
            ("INSERT OR REPLACE INTO wiki_meta VALUES (?, ?)", [name, value])
            for name, value in sorted(meta.items(), key=lambda item: item[0] == "version")
        )
    )
    print(f"Upload complete. The database is {turso.size() / 1e9:.2f} GB.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Neutron's Wikipedia database for Turso.")
    parser.add_argument("step", choices=("prepare", "index", "export", "check", "upload", "clean"))
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--work-dir", type=Path, help="default: turso-work in the data folder")
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--longest-list", type=int, default=32_000, help="articles kept per word")
    parser.add_argument("--max-gb", type=float, default=4.2, help="largest database to write")
    parser.add_argument("--out", type=Path, default=Path("wiki.db"))
    parser.add_argument("--max-total-gb", type=float, default=4.5, help="stop uploading here")
    parser.add_argument("--batch-mb", type=float, default=1.0)
    args = parser.parse_args()
    work = args.work_dir or args.data_dir / "turso-work"
    if args.step == "prepare":
        prepare(args.data_dir, work, args.workers)
    elif args.step == "index":
        index_words(work, args.workers, args.longest_list)
    elif args.step == "export":
        export(work, args.out, args.max_gb)
    elif args.step == "check":
        check(Turso())
    elif args.step == "upload":
        upload(Turso(), args.out, args.max_total_gb, args.batch_mb)
    else:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
