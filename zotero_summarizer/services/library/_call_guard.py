"""Warn when a review call outlives its usual stage time; let the transport settle it.

The warning threshold is 3 × p90 of the last 50 completed calls (at least five),
clamped to 600–900 s. Do not send the same call behind its own still-decoding
request: keep its slot until the original returns or the transport raises.
"""
from __future__ import annotations

from collections import deque
import logging
import threading
from time import perf_counter
from typing import Any, Callable

LOGGER = logging.getLogger("zotero_summarizer.llm")

FACTOR, FLOOR_SECONDS, CEILING_SECONDS, MIN_SAMPLES = 3.0, 600.0, 900.0, 5

_LOCK = threading.Lock()
_SECONDS: dict[str, deque[float]] = {}


def deadline(stage: str) -> float | None:
    with _LOCK:
        samples = sorted(_SECONDS.get(stage, ()))
    if len(samples) < MIN_SAMPLES:
        return None
    p90 = samples[min(len(samples) - 1, int(0.9 * len(samples)))]
    return min(CEILING_SECONDS, max(FLOOR_SECONDS, FACTOR * p90))


def _warn_on_stall(stage: str, started: float, limit: float) -> None:
    LOGGER.warning("LLM call stalled stage=%s seconds=%.1f deadline=%.0f — waiting for original request",
                   stage, perf_counter() - started, limit)


def run(call: Callable[[], Any], stage: str, slots: Any = None) -> tuple[Any, float]:
    """``(value, seconds)``; queueing for a slot is not call time."""
    if slots is not None:
        slots.acquire()
    started, limit = perf_counter(), deadline(stage)
    warning = None
    try:
        if limit is not None:
            # The request stays on the caller thread with its existing context and timeout.
            warning = threading.Timer(limit, _warn_on_stall, args=(stage, started, limit))
            warning.daemon = True
            warning.start()
        value = call()
    finally:
        if warning is not None:
            warning.cancel()
        if slots is not None:
            slots.release()
    seconds = perf_counter() - started
    with _LOCK:
        _SECONDS.setdefault(stage, deque(maxlen=50)).append(seconds)
    return value, seconds
