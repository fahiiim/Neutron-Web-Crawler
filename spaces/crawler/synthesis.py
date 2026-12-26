"""Query-focused excerpt extraction and extractive grounded answer synthesis."""

import asyncio
import re
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple
import urllib.parse

try:
    from .db_turso import (
        _term_matches_text,
        sanitize_fts_terms,
        score_document_relevance,
    )
    from .dedup import extract_domain_host
    from .passages import (
        Passage,
        best_coverage,
        group_by_document,
        pick_sentence,
        rank_passages,
        share_of_question_covered,
    )
    from .reranker import rerank
except ImportError:
    from db_turso import (
        _term_matches_text,
        sanitize_fts_terms,
        score_document_relevance,
    )
    from dedup import extract_domain_host
    from passages import (
        Passage,
        best_coverage,
        group_by_document,
        pick_sentence,
        rank_passages,
        share_of_question_covered,
    )
    from reranker import rerank

_EXCERPT_CHARS = 480
_PASSAGES_PER_RESULT = 3
_MIN_ANSWER_COVERAGE = 0.4

# How often the written answer was right on 200 benchmark questions, by how much of the
# question its best passage covered. Below the last step it was never right.
_CONFIDENCE_BY_COVERAGE = ((0.9, "High", 0.78), (0.8, "High", 0.74), (0.4, "Moderate", 0.46))
_GEMINI_CHARS_PER_SOURCE = 1400

_PROTECT_WORDS_RE = re.compile(
    r"\b(?:Dr|Mr|Mrs|Ms|Prof|Sr|Jr|St|vs|etc|Fig|No|al|e\.g|i\.e|U\.S)\.",
    flags=re.IGNORECASE,
)
_INITIAL_DOT_RE = re.compile(r"(^|[\s(.\u0000])([A-Z])\.(?=\s*[A-Z])")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[])|\n+")
_INLINE_REF_RE = re.compile(
    r"\s*\[(?:\d+|citation needed|edit|update|clarification needed|note\s*\d+)\]",
    flags=re.IGNORECASE,
)
_IPA_PARENS_RE = re.compile(
    r"(?:(?<=\()|(?<=[;,]))\s*(?:(?:US|UK)\s*:\s*)?/[^/\n]{2,60}/(?:\s*(?:ⓘ|listen))?",
    flags=re.IGNORECASE,
)
_EMPTY_PAREN_SEP_RE = re.compile(r"\(\s*[;,:\s]+")
_PHOTO_AGENCIES = (
    r"(?:Getty Images|AP Photo|Reuters|AFP|Shutterstock|iStock|Alamy|Associated Press|Bloomberg)"
)
_PHOTO_CREDIT_PARENS_RE = re.compile(
    rf"\([^)]*\b{_PHOTO_AGENCIES}\b[^)]*\)",
    flags=re.IGNORECASE,
)
_PHOTO_CREDIT_PREFIX_RE = re.compile(
    rf"(?:^|(?<=[.!?]\s))[^.!?\n]{{0,120}}?(?:/\s*|photo\s+by\s+|credit:\s*){_PHOTO_AGENCIES}(?:\s+via\s+[A-Z][\w\s]{{0,30}})?[:.\s-]*",
    flags=re.IGNORECASE,
)
_SENTINEL = "\u0000"
_BOILERPLATE_PHRASES = (
    "accept cookies",
    "cookie policy",
    "privacy policy",
    "sign in to",
    "create account",
    "all rights reserved",
    "subscribe to our",
    "enable javascript",
    "click here",
)
_DEFINITION_CUE_RE = re.compile(
    r"\b(?:is a|is an|are a|refers to|known as|created by|written by|"
    r"authored by|founded by|uses a|works by)\b",
    flags=re.IGNORECASE,
)


def _sanitize_prose(text: str) -> str:
    """Remove markdown URLs, footnote brackets, Wikipedia IPA, and photo credits."""
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    s = re.sub(r"(?:View image online\s*)?\(https?://[^)\s]+\)", "", s, flags=re.IGNORECASE)
    s = _INLINE_REF_RE.sub("", s)
    s = _PHOTO_CREDIT_PARENS_RE.sub("", s)
    s = _PHOTO_CREDIT_PREFIX_RE.sub("", s)
    s = _IPA_PARENS_RE.sub("", s)
    s = re.sub(r"\s*(?:\(\s*listen\s*\)|ⓘ)\s*", " ", s, flags=re.IGNORECASE)
    s = _EMPTY_PAREN_SEP_RE.sub("(", s)
    s = re.sub(r"\(\s*\(", "(", s)
    s = re.sub(r"\(\s*\)", "", s)
    return re.sub(r"\s{2,}", " ", s).strip()


def _clean_sentences(raw_text: str) -> List[str]:
    """Split text/markdown into clean declarative prose sentences."""
    cleaned_lines: List[str] = []
    in_code = False
    for line in (raw_text or "").splitlines():
        s = line.strip()
        if s.startswith("```"):
            in_code = not in_code
            continue
        if in_code or not s or s.startswith("#"):
            continue
        s = s.lstrip(">-*• ").strip()
        s = _sanitize_prose(s)
        if s:
            cleaned_lines.append(s)

    joined = " ".join(cleaned_lines)
    protected = _PROTECT_WORDS_RE.sub(lambda m: m.group(0)[:-1] + _SENTINEL, joined)
    for _ in range(3):
        protected = _INITIAL_DOT_RE.sub(
            lambda m: f"{m.group(1)}{m.group(2)}{_SENTINEL}", protected
        )
    parts = [
        p.replace(_SENTINEL, ".").strip()
        for p in _SENTENCE_SPLIT_RE.split(protected)
        if p.strip()
    ]
    return parts


def _token_jaccard(a: str, b: str) -> float:
    sa = set(re.findall(r"[a-z0-9]{3,}", a.lower()))
    sb = set(re.findall(r"[a-z0-9]{3,}", b.lower()))
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def _document_text(doc: Dict[str, Any]) -> str:
    """Return the fullest text available for a search result."""
    for field in ("full_text", "_full_text", "raw_snippet", "snippet"):
        text = str(doc.get(field) or "")
        if text.strip():
            return text
    return ""


def _fit_excerpt(query: str, text: str, max_len: int) -> str:
    """Shorten an excerpt to the run of sentences that covers most of the question."""
    if len(text) <= max_len:
        return text
    sentences = _clean_sentences(text) or [text]
    best_run, best_share = "", -1.0
    for start in range(len(sentences)):
        run = sentences[start]
        for sentence in sentences[start + 1 :]:
            if len(run) + len(sentence) + 1 > max_len:
                break
            run = f"{run} {sentence}"
        share = share_of_question_covered(query, run)
        if share > best_share:
            best_run, best_share = run, share
    if len(best_run) > max_len:
        best_run = best_run[: max_len - 3].rsplit(" ", 1)[0] + "..."
    return best_run


def extract_query_focused_snippet(query: str, text: str, max_len: int = 320) -> str:
    """Return the excerpt of a page that best matches the question."""
    clean_full = _sanitize_prose(" ".join((text or "").split()))
    if len(clean_full) <= max_len:
        return clean_full
    ranked = rank_passages(query, [{"text": text}], limit=1)
    excerpt = _sanitize_prose(ranked[0].text) if ranked else ""
    if excerpt:
        return _fit_excerpt(query, excerpt, max_len)
    return clean_full[:max_len].rsplit(" ", 1)[0] + "..."


def extract_query_highlights(
    query: str,
    text: str,
    num_highlights: int = 2,
    max_chars_per_highlight: int = 250,
) -> List[str]:
    """Extract the separate excerpts of a page that best match the question."""
    ranked = rank_passages(query, [{"text": text}], limit=num_highlights * 6)
    best = group_by_document(ranked, per_document=num_highlights).get(0, [])
    highlights = [
        _fit_excerpt(query, _sanitize_prose(passage.text), max_chars_per_highlight)
        for passage in best
    ]
    highlights = [highlight for highlight in highlights if highlight]
    if highlights:
        return highlights
    opening = _sanitize_prose(" ".join((text or "").split()))
    return [_fit_excerpt(query, opening, max_chars_per_highlight)] if len(opening) > 30 else []


def calculate_evaluation_metrics(
    query: str,
    docs: List[Dict[str, Any]],
    answer_text: str = "",
    citations: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Compute query concept coverage, grounding faithfulness, and confidence grade."""
    terms = sanitize_fts_terms(query)
    if not terms:
        return {
            "confidence_score": 0.0,
            "confidence_percent": 0,
            "query_coverage": 0.0,
            "grounding_faithfulness": 0.0,
            "relevance_grade": "Insufficient",
            "matched_concepts": [],
            "missing_concepts": [],
            "evaluation_summary": "Empty or non-tokenizable query.",
        }

    core_terms = [t for t in terms if len(t) >= 3] or terms
    evidence_text = " ".join(
        str(d.get("full_text") or d.get("raw_snippet") or d.get("snippet") or d.get("title") or "")
        for d in docs[:5]
    ).lower()

    matched_concepts: List[str] = [t for t in terms if _term_matches_text(t, evidence_text)]
    missing_concepts: List[str] = [t for t in terms if t not in matched_concepts]
    query_coverage = round(len(matched_concepts) / max(1, len(terms)), 3)

    grounding_faithfulness = 1.0
    if answer_text:
        answer_sents = [s.strip() for s in answer_text.split(". ") if len(s.strip()) > 15]
        if answer_sents:
            verified = 0
            for ans_s in answer_sents:
                clean_ans = re.sub(r"\[\d+\]", "", ans_s).strip().lower()
                if any(
                    _token_jaccard(
                        clean_ans,
                        str(d.get("raw_snippet") or d.get("snippet") or d.get("full_text") or "").lower(),
                    )
                    > 0.35
                    for d in docs
                ):
                    verified += 1
            grounding_faithfulness = round(verified / max(1, len(answer_sents)), 3)

    core_matched = [t for t in core_terms if t in matched_concepts]
    core_coverage = len(core_matched) / max(1, len(core_terms))

    confidence_score = round(
        (query_coverage * 0.45) + (core_coverage * 0.35) + (grounding_faithfulness * 0.20),
        3,
    )
    confidence_percent = int(round(confidence_score * 100))

    if confidence_score >= 0.75 and query_coverage >= 0.6:
        relevance_grade = "High"
        eval_summary = (
            f"High Confidence ({confidence_percent}%) · "
            f"{int(query_coverage*100)}% query concept coverage across verified sources"
        )
    elif confidence_score >= 0.45 and query_coverage >= 0.4:
        relevance_grade = "Moderate"
        eval_summary = (
            f"Moderate Confidence ({confidence_percent}%) · "
            f"Partial query coverage ({int(query_coverage*100)}%)"
        )
    elif confidence_score >= 0.20:
        relevance_grade = "Low"
        eval_summary = (
            f"Low Confidence ({confidence_percent}%) · "
            f"Insufficient grounded evidence for query concepts"
        )
    else:
        relevance_grade = "Insufficient"
        eval_summary = (
            f"Insufficient Relevance ({confidence_percent}%) · "
            f"Sources do not verify requested entity"
        )

    return {
        "confidence_score": confidence_score,
        "confidence_percent": confidence_percent,
        "query_coverage": query_coverage,
        "grounding_faithfulness": grounding_faithfulness,
        "relevance_grade": relevance_grade,
        "matched_concepts": matched_concepts,
        "missing_concepts": missing_concepts,
        "evaluation_summary": eval_summary,
    }


def _grade_by_coverage(evaluation: Dict[str, Any], coverage: float) -> Dict[str, Any]:
    """Replace the word-overlap confidence with one measured against real answers."""
    for minimum, grade, confidence in _CONFIDENCE_BY_COVERAGE:
        if coverage >= minimum:
            break
    else:
        grade, confidence = "Low", 0.1
    percent = round(confidence * 100)
    return {
        **evaluation,
        "confidence_score": confidence,
        "confidence_percent": percent,
        "relevance_grade": grade,
        "evaluation_summary": (
            f"{grade} Confidence ({percent}%) · "
            f"best passage covers {round(coverage * 100)}% of the question"
        ),
    }


def _best_sentence(query: str, title: str, passage: str) -> str:
    """Pick the sentence of a passage most likely to state the answer."""
    sentences = [
        sentence
        for sentence in _clean_sentences(passage)
        if len(sentence) >= 12
        and not any(phrase in sentence.lower() for phrase in _BOILERPLATE_PHRASES)
    ]
    return pick_sentence(query, title, sentences)


def _compose_answer(
    query: str,
    docs: Sequence[Dict[str, Any]],
    passages: Sequence[Passage],
    max_sentences: int,
) -> Optional[Dict[str, Any]]:
    """Quote the most relevant sentence from each leading passage, with citations."""
    selected: List[Tuple[str, Passage]] = []
    for passage in passages:
        if len(selected) >= max_sentences:
            break
        if passage.coverage < _MIN_ANSWER_COVERAGE or not docs[passage.doc_index].get("url"):
            continue
        title = str(docs[passage.doc_index].get("title") or "")
        sentence = _best_sentence(query, title, passage.text)
        if sentence and not any(_token_jaccard(sentence, other) >= 0.55 for other, _ in selected):
            selected.append((sentence, passage))
    if not selected:
        return None

    citations: List[Dict[str, Any]] = []
    numbers: Dict[str, int] = {}
    parts: List[str] = []
    evidence: List[Dict[str, Any]] = []
    for sentence, passage in selected:
        doc = docs[passage.doc_index]
        url = str(doc.get("url") or "")
        if url not in numbers:
            numbers[url] = len(citations) + 1
            host = urllib.parse.urlsplit(url).netloc.lower()
            domain = host[4:] if host.startswith("www.") else (host or "web")
            citations.append(
                {
                    "index": numbers[url],
                    "title": str(doc.get("title") or domain),
                    "url": url,
                    "url_hash": str(doc.get("url_hash") or ""),
                    "domain": domain,
                }
            )
        parts.append(f"{sentence.rstrip()} [{numbers[url]}]")
        evidence.append({"full_text": f"{doc.get('title') or ''}. {passage.text}"})

    summary = " ".join(parts)
    evaluation = calculate_evaluation_metrics(
        query, evidence, answer_text=summary, citations=citations
    )
    if evaluation["confidence_score"] < 0.35 or evaluation["query_coverage"] < 0.35:
        return None
    return {
        "summary": summary,
        "citations": citations,
        "mode": "extractive_grounded",
        "evaluation": evaluation,
    }


def synthesize_grounded_answer(
    query: str,
    docs: List[Dict[str, Any]],
    max_sentences: int = 3,
) -> Optional[Dict[str, Any]]:
    """Synthesize a cited extractive answer with evaluation metrics and strict grounding."""
    sources = [doc for doc in docs if str(doc.get("url") or "").strip()]
    passages = rank_passages(
        query, [{"title": doc.get("title"), "text": _document_text(doc)} for doc in sources]
    )
    return _compose_answer(query, sources, passages, max_sentences)


MODE_DOMAINS: Dict[str, Tuple[str, ...]] = {
    "encyclopedia": ("wikipedia.org", "britannica.com", "stanford.edu"),
    "papers": (
        "arxiv.org",
        "acm.org",
        "ieee.org",
        "nature.com",
        "sciencedirect.com",
        "biorxiv.org",
    ),
    "code": (
        "github.com",
        "gitlab.com",
        "stackoverflow.com",
        "python.org",
        "rust-lang.org",
        "docs.",
    ),
    "discussions": ("reddit.com", "ycombinator.com", "lobste.rs", "dev.to"),
}


def filter_hits_by_mode(hits: List[Dict[str, Any]], mode: str) -> List[Dict[str, Any]]:
    """Optionally narrow indexed cache hits to vertical domains when a mode is active."""
    clean_mode = (mode or "all").lower()
    suffixes = MODE_DOMAINS.get(clean_mode)
    if not suffixes:
        return hits
    filtered: List[Dict[str, Any]] = []
    for item in hits:
        host = extract_domain_host(str(item.get("url") or ""))
        if any(s in host for s in suffixes):
            filtered.append(item)
    return filtered


_GEMINI_ENDPOINT_TMPL = (
    "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
)


def _clean_gemini_summary(raw_text: str) -> str:
    """Strip markdown styling or conversational preambles from Gemini output."""
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", (raw_text or "").strip())
    text = re.sub(r"^#+\s*", "", text, flags=re.MULTILINE)
    text = re.sub(
        r"^(?:here(?:'s| is)\s+(?:a|the)\s+summary[:\-\s]*|summary[:\-\s]*)",
        "",
        text,
        flags=re.IGNORECASE,
    )
    return re.sub(r"\s+", " ", text).strip()


async def synthesize_with_gemini(
    query: str,
    synthesis_inputs: List[Dict[str, Any]],
    *,
    api_key: str,
    model: str = "gemini-2.5-flash",
    timeout_seconds: float = 4.5,
) -> Optional[Dict[str, Any]]:
    """Generate a concise cited summary grounded strictly in retrieved sources via Gemini REST."""
    clean_key = (api_key or "").strip()
    if not clean_key or not query.strip() or not synthesis_inputs:
        return None

    texts = [_document_text(doc) for doc in synthesis_inputs]
    passages = rank_passages(
        query,
        [{"title": doc.get("title"), "text": text} for doc, text in zip(synthesis_inputs, texts)],
    )
    relevant = group_by_document(passages, per_document=4)
    order = list(relevant) + [i for i in range(len(synthesis_inputs)) if i not in relevant]

    source_rows: List[Dict[str, Any]] = []
    context_blocks: List[str] = []
    for index in order[:5]:
        doc = synthesis_inputs[index]
        url = str(doc.get("url") or "").strip()
        title = str(doc.get("title") or "").strip()
        body = "\n".join(passage.text for passage in relevant.get(index, [])) or texts[index]
        excerpt = _sanitize_prose(body)[:_GEMINI_CHARS_PER_SOURCE]
        if not url or not excerpt:
            continue
        source_rows.append(doc)
        context_blocks.append(f"[{len(source_rows)}] {title} ({url})\n{excerpt}")

    if not context_blocks:
        return None

    prompt = (
        "Answer the user query concisely in 2 to 4 plain factual sentences using ONLY the sources below.\n"
        "Cite supporting facts inline with [1], [2], etc. matching the numbered sources.\n"
        "Do not invent facts, do not use bullet points or markdown, and do not add intro phrases.\n\n"
        f"Query: {query.strip()}\n\n"
        "Sources:\n" + "\n\n".join(context_blocks)
    )
    endpoint = _GEMINI_ENDPOINT_TMPL.format(model=(model or "gemini-2.5-flash").strip())
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.15, "maxOutputTokens": 260},
    }

    try:
        import httpx

        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            resp = await client.post(
                endpoint,
                headers={"x-goog-api-key": clean_key, "Content-Type": "application/json"},
                json=payload,
            )
            if resp.status_code != 200:
                return None
            data = resp.json()
    except Exception:
        return None

    candidates = data.get("candidates") if isinstance(data, dict) else None
    if not candidates or not isinstance(candidates, list):
        return None
    parts = ((candidates[0] or {}).get("content") or {}).get("parts") or []
    raw_answer = " ".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
    summary = _clean_gemini_summary(raw_answer)
    if len(summary) < 25:
        return None

    all_citations = [
        {
            "index": idx,
            "url": str(doc.get("url") or ""),
            "url_hash": str(doc.get("url_hash") or ""),
            "title": str(doc.get("title") or extract_domain_host(str(doc.get("url") or ""))),
            "domain": extract_domain_host(str(doc.get("url") or "")),
        }
        for idx, doc in enumerate(source_rows, start=1)
        if doc.get("url")
    ]
    referenced = {int(m) for m in re.findall(r"\[(\d+)\]", summary)}
    citations = [c for c in all_citations if c["index"] in referenced] or all_citations[:3]
    eval_metrics = calculate_evaluation_metrics(
        query,
        source_rows,
        answer_text=summary,
        citations=citations,
    )
    if eval_metrics["confidence_score"] < 0.35 or eval_metrics["query_coverage"] < 0.35:
        return None

    return {
        "summary": summary,
        "citations": citations,
        "mode": "gemini_grounded",
        "evaluation": eval_metrics,
    }


def sort_hits_by_relevance(
    clean_query: str, hits: List[Dict[str, Any]], *, mode: str = "all"
) -> List[Dict[str, Any]]:
    """Sort search hits descending by matched term count, relevance boost, then OPIC/BM25 score."""

    def _rank_key(h: Dict[str, Any]) -> Tuple[int, float, float]:
        matched, rel_score = score_document_relevance(
            clean_query,
            h.get("title", ""),
            h.get("snippet", ""),
            h.get("url", ""),
            body_text=str(h.get("_full_text") or h.get("full_text") or ""),
            mode=mode,
        )
        return (matched, rel_score, float(h.get("score") or 0.0))

    return sorted(hits, key=_rank_key, reverse=True)


async def attach_synthesis_and_excerpts(
    query: str,
    docs: List[Dict[str, Any]],
    *,
    include_markdown: bool = False,
    max_sources: int = 5,
    get_payloads_map: Optional[Callable[[List[int]], Awaitable[Dict[int, bytes]]]] = None,
    decompress_fn: Optional[Callable[[bytes], Optional[str]]] = None,
    gemini_api_key: str = "",
    gemini_model: str = "gemini-2.5-flash",
    gemini_timeout_seconds: float = 4.5,
) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Load stored text, rank passages across all results, and write a cited answer.

    Results come back ordered by their best passage, which is also their snippet.
    """
    missing_hashes: List[int] = []
    for doc in docs[: max(max_sources, 10)]:
        if not doc.get("_full_text"):
            try:
                missing_hashes.append(int(doc.get("url_hash") or ""))
            except (TypeError, ValueError):
                continue

    payloads_map: Dict[int, bytes] = {}
    if missing_hashes and get_payloads_map is not None:
        payloads_map = await get_payloads_map(missing_hashes)

    synthesis_inputs: List[Dict[str, Any]] = []
    for doc in docs:
        full_text = str(doc.get("_full_text") or "")
        if not full_text and payloads_map and decompress_fn is not None:
            try:
                stored = payloads_map.get(int(doc.get("url_hash") or 0))
            except (TypeError, ValueError):
                stored = None
            full_text = (decompress_fn(stored) or "") if stored else ""
        synthesis_inputs.append(
            {
                "url_hash": str(doc.get("url_hash") or ""),
                "url": doc.get("url") or "",
                "title": doc.get("title") or "",
                "raw_snippet": doc.get("snippet") or "",
                "full_text": full_text,
            }
        )

    pages = [
        # Results arrive in the order their source ranked them, which is a weak signal
        {"title": item["title"], "text": _document_text(item), "prior": 1.0 / (rank + 1)}
        for rank, item in enumerate(synthesis_inputs)
    ]
    passages = await asyncio.to_thread(rerank, query, pages, rank_passages(query, pages))
    relevant = group_by_document(passages, per_document=_PASSAGES_PER_RESULT)
    order = list(relevant) + [index for index in range(len(docs)) if index not in relevant]

    answer = None
    if (gemini_api_key or "").strip():
        answer = await synthesize_with_gemini(
            query,
            [synthesis_inputs[index] for index in order[:max_sources]],
            api_key=gemini_api_key,
            model=gemini_model,
            timeout_seconds=gemini_timeout_seconds,
        )
    if answer is None:
        answer = _compose_answer(query, synthesis_inputs, passages, max_sentences=3)

    formatted_docs: List[Dict[str, Any]] = []
    for index in order:
        clean_doc = {k: v for k, v in docs[index].items() if k != "_full_text"}
        body = _document_text(synthesis_inputs[index])
        excerpts = [
            _fit_excerpt(query, _sanitize_prose(passage.text), _EXCERPT_CHARS)
            for passage in relevant.get(index, [])
        ]
        excerpts = [excerpt for excerpt in excerpts if excerpt]
        opening = _sanitize_prose(str(clean_doc.get("snippet") or ""))
        clean_doc["snippet"] = excerpts[0] if excerpts else _fit_excerpt(query, opening, 320)
        clean_doc["highlights"] = excerpts
        if include_markdown:
            clean_doc["full_markdown"] = body
        formatted_docs.append(clean_doc)

    coverage = best_coverage(passages) or 0.0
    if answer is not None and coverage < _MIN_ANSWER_COVERAGE:
        answer = None
    if answer is not None:
        evaluation = answer.get("evaluation") or calculate_evaluation_metrics(
            query,
            formatted_docs,
            answer_text=str(answer.get("summary") or ""),
            citations=answer.get("citations"),
        )
        answer["evaluation"] = _grade_by_coverage(evaluation, coverage)

    return formatted_docs, answer


def classify_query_intent(query: str) -> str:
    """Classify search query into 'keyword' (lexical FTS5 BM25) vs 'neural' (semantic/hybrid)."""
    q = (query or "").strip()
    if not q:
        return "keyword"
    # Exact quotes or operator syntax -> keyword
    if (q.startswith('"') and q.endswith('"')) or "site:" in q.lower() or "filetype:" in q.lower():
        return "keyword"
    # Code symbols, function calls, underscore identifiers -> keyword
    if any(ch in q for ch in ("_", "()", "->", "::", "[]", "{}")) or re.search(
        r"\b[a-z]+[A-Z][a-zA-Z0-9]*\b", q
    ):
        return "keyword"
    # Question words, conversational prefixes, natural language phrases -> neural
    low = q.lower()
    words = low.split()
    question_starters = (
        "what",
        "who",
        "whos",
        "whose",
        "whom",
        "when",
        "where",
        "why",
        "how",
        "which",
        "can",
        "explain",
        "tell",
        "compare",
    )
    if words and words[0] in question_starters:
        return "neural"
    if any(
        q_word in words
        for q_word in (
            "best",
            "guide",
            "tutorial",
            "overview",
            "vs",
            "versus",
            "difference",
            "example",
            "recommendation",
        )
    ):
        return "neural"
    if len(words) >= 4 or "?" in q:
        return "neural"
    return "keyword"
