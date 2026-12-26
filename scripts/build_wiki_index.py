"""Build a local keyword index of English Wikipedia for Neutron.

    pip install -r requirements-wiki-index.txt
    python scripts/build_wiki_index.py download   # about 13 GB, can be stopped and resumed
    python scripts/build_wiki_index.py build
    python scripts/build_wiki_index.py model      # 24 MB, judges which passage answers best

Articles come from the FineWiki dataset (CC BY-SA 4.0 and GFDL), pinned to one revision so
every build uses the same text. Only the needed columns are downloaded.
"""

from __future__ import annotations

import argparse
import hashlib
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import sys
import threading
import time
from typing import Any, Dict, Iterator, List, Tuple

DATASET = "HuggingFaceFW/finewiki"
REVISION = "8bd13e72e6a002407649b3e898535f42ceb1aeb9"
FILE_COUNT = 15
COLUMNS = ["title", "text", "infoboxes", "wikidata_id", "bytes_html"]
ROW_GROUPS_PER_PART = 32
DOWNLOAD_ATTEMPTS = 6

MODEL = "Xenova/ms-marco-MiniLM-L-6-v2"  # Apache 2.0, by cross-encoder
MODEL_REVISION = "a09144355adeed5f58c8ed011d209bf8ee5a1fec"
MODEL_FILES = {
    "model.onnx": (
        "onnx/model_quantized.onnx",
        "e9d8ebf845c413e981c175bfe49a3bfa9b3dcce2a3ba54875ee5df5a58639fbe",
    ),
    "tokenizer.json": (
        "tokenizer.json",
        "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
    ),
}

DEFAULT_DATA_DIR = Path.home() / ".local" / "share" / "neutron" / "wikipedia"
DEFAULT_MODEL_DIR = DEFAULT_DATA_DIR.parent / "models" / "ms-marco-MiniLM-L-6-v2"


def _source_url(file_number: int) -> str:
    return (
        f"https://huggingface.co/datasets/{DATASET}/resolve/{REVISION}"
        f"/data/enwiki/000_{file_number:05d}.parquet"
    )


def _open_source(file_number: int) -> Any:
    import fsspec
    import pyarrow.parquet as pq

    # Exact range reads, so the large columns in between are never downloaded
    handle = fsspec.open(_source_url(file_number), cache_type="none").open()
    return pq.ParquetFile(handle, pre_buffer=True)


def _with_retries(action: Any, label: str) -> Any:
    for attempt in range(DOWNLOAD_ATTEMPTS):
        try:
            return action()
        except Exception as exc:
            if attempt == DOWNLOAD_ATTEMPTS - 1:
                raise
            pause = min(60, 5 * 2**attempt)
            print(f"{label}: {type(exc).__name__}, retrying in {pause}s", flush=True)
            time.sleep(pause)


def download(data_dir: Path, workers: int) -> None:
    """Fetch the needed columns as small parts, skipping parts already on disk."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    parts_dir = data_dir / "parts"
    parts_dir.mkdir(parents=True, exist_ok=True)
    local = threading.local()

    def group_count(file_number: int) -> int:
        return _with_retries(
            lambda: _open_source(file_number).num_row_groups, f"file {file_number}"
        )

    with ThreadPoolExecutor(workers) as pool:
        counts = list(pool.map(group_count, range(FILE_COUNT)))
    parts = [
        (number, start, min(start + ROW_GROUPS_PER_PART, count))
        for number, count in enumerate(counts)
        for start in range(0, count, ROW_GROUPS_PER_PART)
    ]
    (data_dir / "parts.json").write_text(json.dumps({"revision": REVISION, "count": len(parts)}))
    started, done, lock = time.monotonic(), 0, threading.Lock()

    def fetch(part: Tuple[int, int, int]) -> None:
        nonlocal done
        number, start, stop = part
        target = parts_dir / f"{number:02d}-{start:04d}.parquet"
        if not target.exists():

            def read() -> Any:
                sources: Dict[int, Any] = local.__dict__.setdefault("sources", {})
                try:
                    if number not in sources:
                        sources[number] = _open_source(number)
                    return sources[number].read_row_groups(list(range(start, stop)), columns=COLUMNS)
                except Exception:
                    sources.pop(number, None)
                    raise

            table: pa.Table = _with_retries(read, target.name)
            unfinished = target.with_suffix(".tmp")
            pq.write_table(table, unfinished, compression="zstd")
            os.replace(unfinished, target)
        with lock:
            done += 1
            minutes = (time.monotonic() - started) / 60
            print(f"{done}/{len(parts)} parts, {minutes:.0f} min", flush=True)

    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(fetch, parts))
    print("Download complete.", flush=True)


def download_model(folder: Path) -> None:
    """Fetch the passage-judging model and refuse files that are not the expected ones."""
    import httpx

    folder.mkdir(parents=True, exist_ok=True)
    for name, (source, expected) in MODEL_FILES.items():
        url = f"https://huggingface.co/{MODEL}/resolve/{MODEL_REVISION}/{source}"
        response = httpx.get(url, follow_redirects=True, timeout=120.0)
        response.raise_for_status()
        if hashlib.sha256(response.content).hexdigest() != expected:
            sys.exit(f"{name} does not match its expected checksum. Nothing was installed.")
        unfinished = folder / f"{name}.tmp"
        unfinished.write_bytes(response.content)
        os.replace(unfinished, folder / name)
    print(f"Model ready at {folder}")


def _facts(raw: Any) -> str:
    """Turn fact boxes into one "name: value" line per fact."""
    try:
        boxes = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return ""
    lines: List[str] = []
    for box in boxes if isinstance(boxes, list) else []:
        data = box.get("data") if isinstance(box, dict) else None
        for name, value in (data or {}).items():
            line = " ".join(f"{name}: {value}".split())
            if len(line) > 3:
                lines.append(line)
    return "\n".join(lines)


def clean_article(title: str, text: str, infoboxes: Any) -> str:
    """Drop the repeated title and table padding, and add the fact box after the opening."""
    text = re.sub(r"[ \t]{2,}", " ", text or "")
    text = re.sub(r"^\|(?:\s*:?-+:?\s*\|)+\s*$\n?", "", text, flags=re.MULTILINE)
    text = text.removeprefix(f"# {title}").strip()
    facts = _facts(infoboxes)
    if not facts:
        return text
    opening, heading, rest = text.partition("\n## ")
    return f"{opening}\n\n## Key facts\n{facts}\n{heading}{rest}".strip()


def _prominence(wikidata_id: Any, bytes_html: Any) -> int:
    """Estimate how well known a subject is, from 0 to 1000.

    Long articles, and subjects added early to Wikidata, tend to be the better known ones.
    """
    size = min(1.0, max(0.0, (float(bytes_html or 0) / 1_000_000)) ** 0.5)
    digits = re.sub(r"\D", "", str(wikidata_id or ""))
    early = 1.0 - min(1.0, max(0, len(digits) - 2) / 7.0) if digits else 0.0
    return round(1000 * (0.6 * size + 0.4 * early))


def _articles(parts: List[Path]) -> Iterator[Dict[str, Any]]:
    import pyarrow.parquet as pq

    for part in parts:
        yield from pq.read_table(part).to_pylist()


def build(data_dir: Path, threads: int, memory_mb: int, limit_parts: int) -> None:
    """Index every downloaded article, replacing the previous index only when finished."""
    import tantivy

    from spaces.crawler.local_wiki import create_schema

    parts = sorted((data_dir / "parts").glob("*.parquet"))
    manifest = data_dir / "parts.json"
    expected = json.loads(manifest.read_text())["count"] if manifest.exists() else 0
    if not limit_parts and len(parts) != expected:
        sys.exit(f"Only {len(parts)} of {expected} parts are downloaded. Run download first.")
    parts = parts[: limit_parts or None]

    target = data_dir / ("index-sample" if limit_parts else "index")
    unfinished = target.with_name(target.name + ".tmp")
    shutil.rmtree(unfinished, ignore_errors=True)
    unfinished.mkdir(parents=True)

    index = tantivy.Index(create_schema(), path=str(unfinished))
    writer = index.writer(memory_mb * 1_000_000, threads)
    started, count = time.monotonic(), 0
    for row in _articles(parts):
        title = str(row["title"] or "").strip()
        body = clean_article(title, row["text"], row["infoboxes"])
        if not title or not body:
            continue
        writer.add_document(
            tantivy.Document(
                title=title,
                body=body,
                prominence=_prominence(row["wikidata_id"], row["bytes_html"]),
            )
        )
        count += 1
        if count % 250_000 == 0:
            print(f"{count:,} articles, {(time.monotonic() - started) / 60:.1f} min", flush=True)
    writer.commit()
    writer.wait_merging_threads()

    shutil.rmtree(target, ignore_errors=True)
    os.replace(unfinished, target)
    size = sum(item.stat().st_size for item in target.iterdir()) / 1e9
    minutes = (time.monotonic() - started) / 60
    print(f"Indexed {count:,} articles in {minutes:.1f} min, {size:.1f} GB at {target}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Neutron's local Wikipedia index.")
    parser.add_argument("step", choices=("download", "build", "model"))
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--model-dir", type=Path, default=DEFAULT_MODEL_DIR)
    parser.add_argument("--workers", type=int, default=4, help="parallel downloads")
    parser.add_argument("--threads", type=int, default=6, help="indexing threads")
    parser.add_argument("--memory-mb", type=int, default=1200, help="indexing memory")
    parser.add_argument("--limit-parts", type=int, default=0, help="build a small sample index")
    args = parser.parse_args()
    if args.step == "download":
        download(args.data_dir, args.workers)
    elif args.step == "model":
        download_model(args.model_dir)
    else:
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        build(args.data_dir, args.threads, args.memory_mb, args.limit_parts)


if __name__ == "__main__":
    main()
