"""Measure how often Neutron finds the right answer, and how fast.

Asks a running gateway questions from OpenAI's public SimpleQA set and checks whether the
known answer appears in what comes back. The check is plain text matching: no language
model reads the results, so nothing is credited to a model's own memory.

    python scripts/benchmark_answers.py --url http://localhost:8080 --questions 200

Questions are picked with a fixed seed, so two runs with the same options are comparable.
Keep the pace at or below 80 a minute: Wikipedia allows 200 requests a minute and each
search uses two.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import io
import json
import random
import re
import statistics
import time
from typing import Any, Dict, List, Tuple
import unicodedata

import httpx

DATASET_URL = (
    "https://openaipublic.blob.core.windows.net/simple-evals/simple_qa_test_set.csv"
)
_MONTHS = (
    "january february march april may june july august september october november december"
).split()


def normalize(text: str) -> str:
    """Reduce text to lowercase words and numbers so formatting cannot hide a match."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower()
    text = re.sub(r"(?<=\d),(?=\d{3})", "", text.replace("’", "'"))
    text = re.sub(r"[^a-z0-9.%$£€']+", " ", text)
    text = re.sub(r"\.(?!\d)|(?<!\d)\.", " ", text)
    return " ".join(text.replace("'", "").split())


def can_be_checked(answer: str) -> bool:
    """Skip answers such as "7" that would match almost any page by accident."""
    clean = normalize(answer)
    return len(clean) >= 3 and not re.fullmatch(r"\d{1,2}", clean)


def contains_answer(answer: str, text: str) -> bool:
    """Return True when the text states the answer, allowing dates in another order."""
    expected = normalize(re.sub(r"\([^)]*\)", "", answer)) or normalize(answer)
    haystack = f" {normalize(text)} "
    if f" {expected} " in haystack or f" {expected.removeprefix('the ')} " in haystack:
        return True

    words = expected.split()
    month = next((word for word in words if word in _MONTHS), None)
    if month is None:
        return False
    year = next((word for word in words if re.fullmatch(r"1\d{3}|20\d{2}", word)), None)
    day = next((word for word in words if re.fullmatch(r"\d{1,2}", word)), None)
    if not (year or day):
        return False
    for match in re.finditer(rf"\b{month}\b", haystack):
        nearby = haystack[max(0, match.start() - 12) : match.end() + 14]
        if (not year or year in nearby) and (
            not day or re.search(rf"\b0?{day}(?:st|nd|rd|th)?\b", nearby)
        ):
            return True
    return False


def load_questions(count: int, seed: int) -> List[Tuple[str, str]]:
    """Download the public question set and pick a repeatable sample."""
    response = httpx.get(DATASET_URL, timeout=60.0)
    response.raise_for_status()
    rows = [
        (row["problem"].strip(), row["answer"].strip())
        for row in csv.DictReader(io.StringIO(response.text))
        if can_be_checked(row["answer"])
    ]
    random.Random(seed).shuffle(rows)
    return rows[:count]


async def ask(client: httpx.AsyncClient, url: str, question: str, answer: str) -> Dict[str, Any]:
    """Send one question and record where, if anywhere, the right answer came back."""
    started = time.perf_counter()
    try:
        response = await client.post(
            f"{url}/search",
            json={
                "query": question,
                "numResults": 10,
                "contents": {"text": True, "highlights": True},
            },
        )
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        return {"question": question, "expected": answer, "error": repr(exc)}
    seconds = time.perf_counter() - started

    results = payload.get("results") or []
    excerpts = [" ".join(item.get("highlights") or []) for item in results]
    summary = payload.get("answer") or ""
    return {
        "question": question,
        "expected": answer,
        "seconds": round(seconds, 3),
        "on_a_returned_page": any(
            contains_answer(answer, item.get("text") or "") for item in results
        ),
        "in_first_excerpts": contains_answer(answer, " ".join(excerpts[:1])),
        "in_top_5_excerpts": any(contains_answer(answer, text) for text in excerpts[:5]),
        "in_summary": contains_answer(answer, summary),
        "summary": summary,
        "urls": [item.get("url") for item in results],
    }


async def run(args: argparse.Namespace) -> List[Dict[str, Any]]:
    """Ask every question at a steady pace."""
    questions = load_questions(args.questions, args.seed)
    url = args.url.rstrip("/")
    slots = asyncio.Semaphore(2)
    started = time.monotonic()

    async with httpx.AsyncClient(timeout=60.0) as client:

        async def paced(index: int, question: str, answer: str) -> Dict[str, Any]:
            due = started + index * 60.0 / args.per_minute
            await asyncio.sleep(max(0.0, due - time.monotonic()))
            async with slots:
                return await ask(client, url, question, answer)

        return await asyncio.gather(
            *(paced(index, *item) for index, item in enumerate(questions))
        )


def report(rows: List[Dict[str, Any]]) -> None:
    """Print the share of right answers and the time per search."""
    answered = [row for row in rows if "error" not in row]
    print(f"Questions: {len(rows)}, failed requests: {len(rows) - len(answered)}")
    if not answered:
        print(f"Every request failed. First error: {rows[0]['error'] if rows else 'none sent'}")
        return
    for label, key in (
        ("Right answer in the first result's excerpts", "in_first_excerpts"),
        ("Right answer in the top 5 results' excerpts", "in_top_5_excerpts"),
        ("Right answer in the written summary", "in_summary"),
        ("Right answer on any returned page", "on_a_returned_page"),
    ):
        # Failed requests count as wrong answers
        found = sum(bool(row[key]) for row in answered)
        print(f"  {label:46} {found / len(rows):6.1%}")
    times = sorted(row["seconds"] for row in answered)
    print(
        f"  Seconds per search: median {statistics.median(times):.2f}, "
        f"90th percentile {times[int(0.9 * (len(times) - 1))]:.2f}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark right answers and speed.")
    parser.add_argument("--url", default="http://localhost:8080", help="gateway address")
    parser.add_argument("--questions", type=int, default=200)
    parser.add_argument("--per-minute", type=float, default=75.0)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--save", help="write every question and result to this JSON file")
    args = parser.parse_args()

    rows = asyncio.run(run(args))
    report(rows)
    if args.save:
        with open(args.save, "w", encoding="utf-8") as handle:
            json.dump(rows, handle, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    main()
