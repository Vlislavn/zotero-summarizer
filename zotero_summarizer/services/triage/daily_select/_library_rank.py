"""H12b Today order: equal-weight population z-scores of library kNN and the A0 key."""
from __future__ import annotations

import logging
import sqlite3
from typing import Any

import numpy as np

from zotero_summarizer.services._common import state
from zotero_summarizer.storage.corpus_today import MODEL

LOGGER = logging.getLogger(__name__)


def _z(values) -> np.ndarray:
    x = np.asarray(values, dtype=np.float64)
    known = np.isfinite(x)
    result = np.zeros_like(x)
    present = x[known]
    if present.size and np.ptp(present) > 0:
        result[known] = (present - present.mean()) / (present.std() + 1e-9)
    return result


def goal_library_keys(candidates: list[dict[str, Any]], day: str) -> tuple[np.ndarray, np.ndarray] | None:
    """Return blend keys and a mask of candidates with a library score."""
    if not candidates:
        return None
    cache = state().embedding_cache
    if cache is None or cache.model_name != MODEL:
        return None
    try:
        library = cache.today_library()
    except (OSError, sqlite3.Error) as exc:
        LOGGER.warning("Today library snapshot unavailable: %s", exc)
        return None
    if not np.any(library.dates < day):
        return None
    library_scores = library.knn5(day, candidates, cache.today_feed_vectors(candidates))
    has_library_score = np.isfinite(library_scores)
    if not has_library_score.any():
        return None
    return _z(library_scores) + _z([cand["rank_score"] for cand in candidates]), has_library_score


def attach_goal_library_keys(candidates: list[dict[str, Any]], day: str) -> None:
    """Apply after ``attach_goal_cos_keys``; no library vectors means goal-only order."""
    for cand in candidates:
        cand["selection_evidence"]["rank"]["key"] = None  # do not expose an opt-in score, even on fallback
    scores = goal_library_keys(candidates, day)
    if scores is None:
        return
    keys, _ = scores
    for cand, key in zip(candidates, keys):
        cand["rank_score"] = float(key)
        # The why line still describes the closest goal, not the private blend key.
        cand["selection_evidence"]["rank"]["basis"] = "goal_lib"
