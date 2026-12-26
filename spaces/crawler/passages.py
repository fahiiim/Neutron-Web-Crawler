"""Question-aware passage ranking.

Finds the few sentences across a set of pages that most likely answer a question. It
needs no model or network call: each page is scanned once for the question's words, and
only text around those words is scored, so it stays fast on small instances.
"""

from __future__ import annotations

from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass
import math
import re
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple

_MONTH = (
    r"(?:January|February|March|April|May|June|July|August|September|October|"
    r"November|December)"
)
_WORD_RE = re.compile(r"[^\W_]+(?:[.'’\-][^\W_]+)*")
_SENTENCE_END_RE = re.compile(r"[.!?][\"”')\]]*\s+(?=[\"“'(\[]?[A-Z0-9])")
_ABBREVIATION_RE = re.compile(
    r"(?:^|[\s(])(?:Dr|Mr|Mrs|Ms|Prof|Sr|Jr|St|vs|etc|Fig|No|al|Gen|Col|Lt|Rev|Hon|Inc|"
    r"Ltd|Co|ca?|b|d|e\.g|i\.e|U\.S|[A-Z])\.$"
)
_YEAR_RE = re.compile(r"\b(?:1\d{3}|20\d{2})\b")
_NUMBER_RE = re.compile(r"\d[\d,.]*")
_DAY_AND_MONTH_RE = re.compile(
    rf"\b(?:\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH}|{_MONTH}\s+\d{{1,2}})\b"
)
_REFERENCE_RE = re.compile(
    r"\bRetrieved\b|\bISBN\b|\bISSN\b|\bdoi\b|\bArchived from\b|https?://|www\."
)

_FULL_NAME_RE = re.compile(
    r"\b[A-Z][\w'’\-]+(?:\s+(?:[A-Z]\.|de|da|di|van|von|der|bin|al))*\s+[A-Z][\w'’\-]+"
)
_WANTS_PERSON_RE = re.compile(r"^(?:by |to |with |for )?who(?:se|m)?\b")
_WANTS_DATE_RE = re.compile(
    r"\bwhat (?:day|date)\b|\bexact date\b|\b(?:day|date)\b.*\b(?:month|year)\b"
)
_WANTS_YEAR_RE = re.compile(r"\byear\b|^when\b|\bwhen (?:was|did|were|is)\b")
_WANTS_NUMBER_RE = re.compile(
    r"\bhow (?:many|much|old|long|tall|far|high|big|large)\b|"
    r"\b(?:percentage|number|population)\b"
)

# The last words of "how does X work" and "what does X stand for" are only phrasing
_PHRASING_RE = re.compile(
    r"^(how\s.+?)\s+work(?:s|ing)?\s*\??$|^(what\s+do(?:es)?\s.+?)\s+(?:stand\s+for|mean)\s*\??$"
)
# Words that say what kind of page someone wants, not what it is about
_PAGE_KIND_RE = re.compile(
    r"\b(?:best (?:practices?|ways?)|tutorials?|guides?|comparison|versus|vs|examples?|"
    r"explained|introduction|overview|tips)\b"
)
_QUESTION_START_RE = re.compile(r"^(?:\w+ )?(?:who|what|when|where|which|why|how)\b")

_IGNORED_WORDS = frozenset(
    """a about after all also am an and any are as at be been before being both but by can
    could did do does doing during each for from had has have having he her hers him his how
    i if in into is it its itself me more most my no nor not of off on once only or other our
    out over own per she should so some such than that the their them then there these they
    this those through to too under until up upon very was we were what when where which
    while who whom whos whose why will with would you your
    name named called known full exact exactly many much year years day days month months
    date given following according time""".split()
)

# Words that ask for the same fact. Every form is matched as a whole word.
_EQUIVALENT_WORDS: Tuple[Tuple[str, ...], ...] = (
    ("born", "birth"),
    ("die", "died", "dies", "dead", "death"),
    ("marry", "married", "marriage", "wife", "husband", "spouse"),
    ("win", "wins", "won", "winner", "winners", "winning", "recipient", "recipients"),
    ("found", "founded", "founder", "founders", "establish", "established"),
    ("film", "films", "movie", "movies"),
    ("mother", "father", "parent", "parents"),
    ("son", "daughter", "child", "children"),
    ("km", "kilometer", "kilometers", "kilometre", "kilometres"),
    ("tall", "height", "high", "elevation"),
    ("long", "length"),
    ("write", "writes", "wrote", "written", "author", "authored"),
    ("invent", "invented", "inventor", "invention"),
    ("discover", "discovered", "discoverer", "discovery"),
    ("create", "created", "creator", "develop", "developed", "developer"),
    ("direct", "directed", "director"),
    ("paint", "painted", "painter", "painting"),
)
_EQUIVALENTS: Dict[str, Tuple[str, ...]] = {
    word: group for group in _EQUIVALENT_WORDS for word in group
}

# British and American spellings of the same ending
_SPELLING_VARIANTS = (
    (re.compile(r"(met|cent|theat|fib)(?:re|er)"), r"\1(?:re|er)"),
    (re.compile(r"(col|hon|lab|fav|harb|neighb|hum)ou?r"), r"\1ou?r"),
    (re.compile(r"i[sz](e|ed|es|ing|ation)$"), r"i[sz]\1"),
)

# One-to-one accent folding, so positions in folded text match the original text
_ACCENTED = "àáâãäåāăąçćčďđèéêëēėęěğìíîïīįıľłñńňòóôõöøōőŕřśşšţťùúûüūůűųýÿźżž"
_PLAIN = "aaaaaaaaacccddeeeeeeeegiiiiiiillnnnoooooooorrsssttuuuuuuuuyyzzz"
_FOLDED = dict(zip(_ACCENTED + "’", _PLAIN + "'"))
_FOLDED_RE = re.compile(f"[{_ACCENTED}’]")

_MAX_QUESTION_WORDS = 32
_TARGET_CHARS = 300
_MAX_CHARS = 480
_CONTEXT_CHARS = 160
_OVERLAP_WORDS = 12

_K1 = 1.2
_LENGTH_WEIGHT = 0.45
_CONTEXT_TERM_WEIGHT = 1.0
_COVERAGE_WEIGHT = 12.0
_TITLE_WEIGHT = 4.0
_PRIOR_WEIGHT = 2.0
_PHRASE_WEIGHT = 0.5
_DATE_WEIGHT = 1.5
_NUMBER_WEIGHT = 0.9
_NEAR_WEIGHT = 2.0
_NEAR_CHARS = 45
_REFERENCE_PENALTY = 6.0
_OPENING_CHARS = 1200
_OPENING_WEIGHT = 6.0
_LONG_QUESTION_WORDS = 5
_PERSON_WEIGHT = 1.5


@dataclass(frozen=True)
class Passage:
    """A short excerpt with its relevance to the question."""

    score: float
    doc_index: int
    text: str
    coverage: float


@dataclass(frozen=True)
class _Window:
    start: int
    end: int
    context: str = ""


def fold(text: str) -> str:
    """Lowercase and strip accents without changing the length of the text."""
    lowered = text.lower()
    if text.isascii():
        return lowered
    if len(lowered) != len(text):  # a few letters expand when lowercased
        lowered = "".join(ch.lower() if len(ch.lower()) == 1 else ch for ch in text)
    return _FOLDED_RE.sub(lambda match: _FOLDED[match.group()], lowered)


def _stem(word: str) -> str:
    """Strip common English endings."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3]
    if len(word) > 4 and word.endswith("y") and word[-2] not in "aeiou":
        return word[:-1]
    for ending in ("ing", "ed"):
        if len(word) > len(ending) + 2 and word.endswith(ending):
            base = word[: -len(ending)]
            return base[:-1] if len(base) > 3 and base[-1] == base[-2] else base
    if len(word) > 4 and word.endswith("es") and word[-3] in "sxzh":
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        word = word[:-1]
    return word[:-1] if len(word) > 4 and word.endswith("e") else word


def _word_pattern(word: str) -> str:
    """Build a pattern matching a question word in its common written forms."""
    if word.isdigit():
        return re.escape(word)
    stem = _stem(word)
    pattern = re.escape(stem)
    for variant, replacement in _SPELLING_VARIANTS:
        pattern = variant.sub(replacement, pattern)
    doubled = re.escape(stem[-1])
    return rf"{pattern}(?:e?s|e?d|ing|e|ers?|y|ies|'s|{doubled}(?:ed|ing|ers?))?"


def _content_words(text: str) -> List[str]:
    """List the words of folded text, without the ones that carry no meaning."""
    words: List[str] = []
    for token in _WORD_RE.findall(text):
        for part in [token] if "-" not in token else [token, *token.split("-")]:
            part = part[:-2] if part.endswith("'s") else part
            if part.isdigit() or (len(part) > 1 and part not in _IGNORED_WORDS):
                words.append(part)
    return words


def question_words(query: str) -> List[str]:
    """Return the distinct words of a question that carry its meaning, in order."""
    text = fold(query or "").strip()
    phrased = _PHRASING_RE.match(text)
    if phrased:
        text = phrased.group(1) or phrased.group(2)
    if not _QUESTION_START_RE.match(text):
        topic = _content_words(_PAGE_KIND_RE.sub(" ", text))
        words = topic if len(topic) > 1 else _content_words(text)
    else:
        words = _content_words(text)

    unique: Dict[Any, str] = {}
    for word in words:
        unique.setdefault(_EQUIVALENTS.get(word) or _stem(word), word)
    return list(unique.values())[:_MAX_QUESTION_WORDS]


def _question_matcher(words: Sequence[str]) -> "re.Pattern[str]":
    """Compile one pattern that finds every question word, one capture group per word.

    The pattern starts with the set of possible first letters, because Python then skips
    straight to them. That makes it several times faster on long pages.
    """
    initials = set()
    groups: List[str] = []
    for word in words:
        forms = _EQUIVALENTS.get(word)
        patterns = [re.escape(form) for form in forms] if forms else [_word_pattern(word)]
        initials.update(pattern[0] for pattern in patterns)
        groups.append("(" + "|".join(rf"(?<={item[0]}){item[1:]}" for item in patterns) + ")")
    first = f"[{''.join(sorted(initials))}]"
    return re.compile(rf"{first}(?<![^\W_]{first})(?:{'|'.join(groups)})(?![^\W_])")


def share_of_question_covered(query: str, text: str) -> float:
    """Return how many of the question's words a text contains, from 0 to 1."""
    words = question_words(query)
    if not words:
        return 0.0
    found = {match.lastindex for match in _question_matcher(words).finditer(fold(text))}
    return len(found) / len(words)


def _sentence_spans(text: str, start: int, end: int) -> Iterator[Tuple[int, int]]:
    """Yield sentence positions inside one line, keeping abbreviations together."""
    begin = start
    for match in _SENTENCE_END_RE.finditer(text, start, end):
        stop = match.start() + 1
        if _ABBREVIATION_RE.search(text, max(begin, stop - 6), stop):
            continue
        yield begin, match.end()
        begin = match.end()
    if begin < end:
        yield begin, end


def _word_cut_spans(text: str, start: int, end: int) -> Iterator[Tuple[int, int]]:
    """Cut long text without sentences, such as a table, into overlapping pieces."""
    begin = start
    while begin < end:
        stop = min(end, begin + _TARGET_CHARS)
        if stop < end:
            space = text.rfind(" ", begin + 1, stop)
            stop = space if space > begin else stop
        yield begin, stop
        if stop >= end:
            return
        step_back = stop
        for _ in range(_OVERLAP_WORDS):
            space = text.rfind(" ", begin + 1, step_back)
            if space <= begin:
                break
            step_back = space
        begin = step_back if step_back > begin + _TARGET_CHARS // 2 else stop


def _windows(text: str) -> List[_Window]:
    """Split page text into excerpt-sized windows that remember their heading."""
    windows: List[_Window] = []
    pending: List[Tuple[int, int]] = []
    heading = ""
    table_header = ""

    def flush() -> None:
        index = 0
        while index < len(pending):
            begin, stop = pending[index]
            following = index + 1
            while (
                following < len(pending)
                and stop - begin < _TARGET_CHARS
                and pending[following][1] - begin <= _MAX_CHARS
            ):
                stop = pending[following][1]
                following += 1
            windows.append(_Window(begin, stop, f"{heading} {table_header}".strip()))
            # Repeat the last sentence so a fact and its subject stay together
            index = following - 1 if following - index > 1 and following < len(pending) else following
        pending.clear()

    position = 0
    for line in text.split("\n"):
        start, end = position, position + len(line)
        position = end + 1
        if not line.strip():
            continue
        if line.startswith("#"):
            flush()
            heading, table_header = line.lstrip("# ").strip()[:_CONTEXT_CHARS], ""
            continue
        is_row = " | " in line
        if is_row and not table_header:
            flush()
            table_header = line[:_CONTEXT_CHARS]
        elif not is_row and table_header:
            flush()
            table_header = ""
        for span_start, span_end in _sentence_spans(text, start, end):
            if span_end - span_start <= _MAX_CHARS:
                pending.append((span_start, span_end))
                continue
            flush()
            opening = text[span_start : span_start + _CONTEXT_CHARS]
            for piece, (cut_start, cut_end) in enumerate(
                _word_cut_spans(text, span_start, span_end)
            ):
                context = f"{heading} {opening}" if piece else heading
                windows.append(_Window(cut_start, cut_end, context.strip()))
    flush()
    return windows


class _Question:
    """What a question asks about, and what kind of value would answer it."""

    def __init__(self, query: str) -> None:
        folded = fold(query or "").strip()
        self.words = question_words(query)
        self.matcher = _question_matcher(self.words) if self.words else None
        self._all_words = frozenset(_WORD_RE.findall(folded))
        self._years = frozenset(_YEAR_RE.findall(folded))
        if _WANTS_PERSON_RE.search(folded):
            self._value_re, self._value_weight = _FULL_NAME_RE, _PERSON_WEIGHT
        elif _WANTS_DATE_RE.search(folded):
            self._value_re, self._value_weight = _DAY_AND_MONTH_RE, _DATE_WEIGHT
        elif _WANTS_YEAR_RE.search(folded):
            self._value_re, self._value_weight = _YEAR_RE, _DATE_WEIGHT
        elif _WANTS_NUMBER_RE.search(folded):
            self._value_re, self._value_weight = _NUMBER_RE, _NUMBER_WEIGHT
        else:
            self._value_re, self._value_weight = None, 0.0

    def terms_in(self, text: str) -> frozenset:
        """Return the positions of the question words that a text contains."""
        if self.matcher is None:
            return frozenset()
        return frozenset(m.lastindex - 1 for m in self.matcher.finditer(fold(text)))

    def value_bonus(self, text: str, implied: frozenset = frozenset()) -> float:
        """Reward a value of the right kind, and more so next to the word asked about.

        ``implied`` holds words the page title already covers, such as the subject.
        """
        if self._value_re is None or self.matcher is None:
            return 0.0
        values = [
            match.start()
            for match in self._value_re.finditer(text)
            if match.group() not in self._years
            and not set(_WORD_RE.findall(fold(match.group()))) <= self._all_words
        ]
        if not values:
            return 0.0
        asked = [
            m.start() for m in self.matcher.finditer(fold(text)) if m.lastindex - 1 not in implied
        ]
        is_near = any(abs(value - word) <= _NEAR_CHARS for value in values for word in asked)
        return self._value_weight + (_NEAR_WEIGHT if is_near else 0.0)


def pick_sentence(query: str, title: str, sentences: Sequence[str]) -> str:
    """Pick the sentence most likely to state the answer.

    A page about the subject rarely repeats its name in every sentence, so words covered
    by the title count for little and the rest of the question decides.
    """
    question = _Question(query)
    if not question.words or not sentences:
        return ""
    implied = question.terms_in(title)
    asked = frozenset(range(len(question.words))) - implied or implied

    def score(sentence: str) -> float:
        found = question.terms_in(sentence)
        return (
            len(found & asked) / len(asked)
            + 0.3 * len(found) / len(question.words)
            + 0.33 * question.value_bonus(sentence, implied)
        )

    return max(sentences, key=score)


def rank_passages(
    query: str,
    docs: Sequence[Mapping[str, Any]],
    *,
    limit: int = 60,
) -> List[Passage]:
    """Rank excerpts from all documents together, best first.

    Each document is a mapping with ``title`` and ``text``. An optional ``prior`` between
    0 and 1 carries how highly the source search engine ranked the page.
    """
    question = _Question(query)
    words, matcher = question.words, question.matcher
    if matcher is None:
        return []

    candidates: List[Tuple[int, _Window, Dict[int, float], int, int]] = []
    document_frequency: Counter = Counter()
    title_terms: List[frozenset] = []
    title_sizes: List[int] = []
    window_count = 0
    total_length = 0

    for doc_index, doc in enumerate(docs):
        text = str(doc.get("text") or "")
        title = fold(str(doc.get("title") or ""))
        title_terms.append(question.terms_in(title))
        title_words = set(re.split(r"[^\w']+", title)) - _IGNORED_WORDS - {""}
        title_sizes.append(max(1, len(title_words), len(title_terms[-1])))

        hits = [(m.start(), m.end(), m.lastindex - 1) for m in matcher.finditer(fold(text))]
        starts = [hit[0] for hit in hits]
        references = [m.start() for m in _REFERENCE_RE.finditer(text)]
        context_terms: Dict[str, frozenset] = {}

        for window in _windows(text):
            window_count += 1
            total_length += window.end - window.start
            low, high = bisect_left(starts, window.start), bisect_left(starts, window.end)
            counts: Dict[int, float] = {}
            phrases = 0
            for index in range(low, high):
                begin, _, term = hits[index]
                counts[term] = counts.get(term, 0.0) + 1.0
                if (
                    index > low
                    and term == hits[index - 1][2] + 1
                    and begin - hits[index - 1][1] <= 2
                ):
                    phrases += 1
            if window.context:
                if window.context not in context_terms:
                    context_terms[window.context] = frozenset(
                        m.lastindex - 1 for m in matcher.finditer(fold(window.context))
                    )
                for term in context_terms[window.context]:
                    counts.setdefault(term, _CONTEXT_TERM_WEIGHT)
            document_frequency.update(counts.keys())
            if counts or title_terms[doc_index]:
                cited = bisect_left(references, window.end) - bisect_left(references, window.start)
                candidates.append((doc_index, window, counts, phrases, cited))

    if not candidates:
        return []

    average_length = max(1.0, total_length / window_count)
    weights = [
        math.log(
            1.0
            + (window_count - document_frequency[term] + 0.5)
            / (document_frequency[term] + 0.5)
        )
        for term in range(len(words))
    ]
    total_weight = sum(weights) or 1.0
    # Short questions ask for basic facts, which articles state in their opening
    opening_weight = _OPENING_WEIGHT * max(0.0, min(1.0, (_LONG_QUESTION_WORDS - len(words)) / 2.0))

    scored: List[Tuple[float, float, int, _Window]] = []
    for doc_index, window, counts, phrases, cited in candidates:
        length_factor = _K1 * (
            1.0
            - _LENGTH_WEIGHT
            + _LENGTH_WEIGHT * (window.end - window.start) / average_length
        )
        score = sum(
            weights[term] * count * (_K1 + 1.0) / (count + length_factor)
            for term, count in counts.items()
        )
        in_title = title_terms[doc_index]
        coverage = sum(weights[term] for term in in_title.union(counts)) / total_weight
        score += _COVERAGE_WEIGHT * coverage
        title_match = len(in_title) / title_sizes[doc_index]
        score += _TITLE_WEIGHT * title_match
        if window.start < _OPENING_CHARS:
            score += opening_weight * title_match
        score += _PRIOR_WEIGHT * float(docs[doc_index].get("prior") or 0.0)
        score += _PHRASE_WEIGHT * min(4, phrases)
        if cited:
            score -= _REFERENCE_PENALTY * min(1.0, cited / 2.0)
        scored.append((score, coverage, doc_index, window))

    # The answer-type check reads the text, so it runs only on the leading candidates
    scored.sort(key=lambda item: -item[0])
    ranked: List[Passage] = []
    for score, coverage, doc_index, window in scored[: limit * 3]:
        excerpt = " ".join(str(docs[doc_index].get("text") or "")[window.start : window.end].split())
        if excerpt:
            bonus = question.value_bonus(excerpt, title_terms[doc_index])
            ranked.append(Passage(score + bonus, doc_index, excerpt, coverage))
    ranked.sort(key=lambda passage: -passage.score)
    return ranked[:limit]


def group_by_document(
    passages: Sequence[Passage], *, per_document: int = 3
) -> Dict[int, List[Passage]]:
    """Group ranked passages by page, keeping pages in order of their best passage."""
    grouped: Dict[int, List[Passage]] = {}
    for passage in passages:
        kept = grouped.setdefault(passage.doc_index, [])
        if len(kept) < per_document and not any(_overlaps(passage.text, other.text) for other in kept):
            kept.append(passage)
    return grouped


def _overlaps(first: str, second: str) -> bool:
    """Return True when two excerpts repeat most of the same text."""
    shorter, longer = sorted((first, second), key=len)
    middle = shorter[len(shorter) // 4 : len(shorter) // 4 + max(20, len(shorter) // 2)]
    return bool(middle) and middle in longer


def best_coverage(passages: Sequence[Passage]) -> Optional[float]:
    """Return how much of the question the leading excerpts cover, from 0 to 1."""
    return max((passage.coverage for passage in passages[:5]), default=None)
