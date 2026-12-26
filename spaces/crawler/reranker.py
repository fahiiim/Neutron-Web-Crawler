"""Re-order the leading passages with a small question-answering relevance model.

Word matching finds the passages that mention the right things; the model then judges
which of them answers the question. It runs on the CPU and is optional: without the model
files or the ``onnxruntime`` and ``tokenizers`` packages, the word-based order is kept.
Get the files with ``python scripts/build_wiki_index.py model``.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import replace
import os
import threading
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

try:
    from .config import settings
    from .logging_utils import get_logger
    from .passages import Passage
except ImportError:
    from config import settings
    from logging_utils import get_logger
    from passages import Passage

logger = get_logger("neutron.reranker")

_PASSAGES_READ = 24
_WORD_SCORE_WEIGHT = 0.1
_MAX_TOKENS = 192
_BATCH = 4  # small batches of similar length waste less time on padding
_MAX_THREADS = 6
_MAX_STORED_SCORES = 4096

_loaded: Dict[str, Optional[Tuple[Any, Any]]] = {}
_load_lock = threading.Lock()
_scores: "OrderedDict[Tuple[str, str], float]" = OrderedDict()
_scores_lock = threading.Lock()


def _load() -> Optional[Tuple[Any, Any]]:
    """Load the model once. Return None when it is not set up."""
    folder = os.path.expanduser(settings.RERANK_MODEL or "")
    if not folder:
        return None
    with _load_lock:
        if folder not in _loaded:
            _loaded[folder] = None
            try:
                import onnxruntime
                from tokenizers import Tokenizer

                options = onnxruntime.SessionOptions()
                options.intra_op_num_threads = min(_MAX_THREADS, os.cpu_count() or 1)
                session = onnxruntime.InferenceSession(
                    os.path.join(folder, "model.onnx"),
                    options,
                    providers=["CPUExecutionProvider"],
                )
                tokenizer = Tokenizer.from_file(os.path.join(folder, "tokenizer.json"))
                tokenizer.enable_truncation(_MAX_TOKENS)
                tokenizer.enable_padding()
                _loaded[folder] = (session, tokenizer)
            except Exception as exc:
                logger.warning("reranker_unavailable", error=str(exc))
        return _loaded[folder]


def _score(model: Tuple[Any, Any], question: str, texts: Sequence[str]) -> List[float]:
    """Score texts, reusing scores already computed for the same question."""
    import numpy

    session, tokenizer = model
    with _scores_lock:
        known = {text: _scores.get((question, text)) for text in texts}
    missing = sorted((text for text, score in known.items() if score is None), key=len)
    for start in range(0, len(missing), _BATCH):
        batch = missing[start : start + _BATCH]
        encoded = tokenizer.encode_batch([(question, text) for text in batch])
        inputs = {
            "input_ids": [item.ids for item in encoded],
            "attention_mask": [item.attention_mask for item in encoded],
            "token_type_ids": [item.type_ids for item in encoded],
        }
        output = session.run(
            None, {name: numpy.array(rows, dtype="int64") for name, rows in inputs.items()}
        )[0]
        known.update((text, float(row[0])) for text, row in zip(batch, output))
    with _scores_lock:
        for text in missing:
            _scores[(question, text)] = known[text] or 0.0
        while len(_scores) > _MAX_STORED_SCORES:
            _scores.popitem(last=False)
    return [known[text] or 0.0 for text in texts]


def rerank(
    question: str, docs: Sequence[Mapping[str, Any]], passages: List[Passage]
) -> List[Passage]:
    """Put the passages that answer the question first, keeping the rest in order."""
    model = _load() if passages else None
    if model is None:
        return passages
    leading, rest = passages[:_PASSAGES_READ], passages[_PASSAGES_READ:]
    texts = [f"{docs[item.doc_index].get('title') or ''}. {item.text}" for item in leading]
    try:
        scores = _score(model, question, texts)
    except Exception as exc:
        logger.warning("reranking_failed", error=str(exc))
        return passages
    judged = [
        replace(item, score=score + _WORD_SCORE_WEIGHT * item.score)
        for item, score in zip(leading, scores)
    ]
    judged.sort(key=lambda item: -item.score)
    return judged + rest
