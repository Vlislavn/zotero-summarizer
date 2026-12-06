"""Keep a small pool of Today candidates analyzed ahead of the user's visit.

The displayed top 15 precede the usual control ranking; ``daily_select``'s
``recommendation`` decides what Today shows. One background thread prepares one
paper at a time through the existing deep-review worker and cache: headless
acquisition, no Zotero write, no visible browser. Current results, negative ones
included, are reused; matching source rejections cool down across runs. A process exit
loses only the paper in flight. Activation is ``quality_review.auto_on_tick_k``
(papers per run, 0 = off): a feed tick starts a run, and so does ``schedule_on_startup``
shortly after launch (``serve`` runs no tick loop, so Today would stay empty until a
manual batch). A run plans nothing when Today already has its target ready; the latch
keeps runs single-flight.
"""
from __future__ import annotations

import threading
import time
from collections import Counter
from collections.abc import Callable, Collection
from pathlib import Path
from statistics import fmean
from typing import Any

from zotero_summarizer.models.providers import resolve_stage
from zotero_summarizer.runtime import request_memo
from zotero_summarizer.services._common import LOGGER, state
from zotero_summarizer.services._io import now_iso
from zotero_summarizer.services.library import _review_attempt, _review_failures
from zotero_summarizer.services.library._flight import FlightLatch, run_in_background
from zotero_summarizer.services.triage.daily_select import DailySlate, assemble_daily_slate, ranked_unhandled_candidates
from zotero_summarizer.services.triage.daily_select._recommendation import recommendation, review_entry

TARGET_READY = 20   # eligible-or-pending items to keep ahead of Today (shows <= 15)
SCAN_LIMIT = 60     # control candidates to consider after the priority slice
LOOKBACK_HOURS = 168
TODAY_K = 15
_POLL_SECONDS = 5
_STARTUP_LATCH_POLLS = 6
STARTUP_DELAY_SECONDS = 30  # let startup imports settle before the first run

_latch = FlightLatch()
_visit: tuple[Path, tuple[str, ...]] | None = None
_last_run_errors: dict[str, str] = {}  # Transient diagnostics only; never used to suppress auto-review.
_active_paper: tuple[str, dict[str, Any]] | None = None  # The worker replaces the whole snapshot.
_REVIEW_STAGE = "deep_review"
_REVIEW_FAILED = "The review could not finish. Retry later."


def _slate_keys(slate: DailySlate) -> tuple[str, ...]:
    papers = (*slate.papers, *slate.overflow, *slate.unreviewed)[:TODAY_K]
    return tuple(paper.stable_feed_key for paper in papers if paper.stable_feed_key)


def remember_slate(db_path: Path, slate: DailySlate) -> None:
    """Use the last default-window Today response's exact order in this process."""
    global _visit
    _visit = db_path, _slate_keys(slate)


def _priority_keys(db_path: Path) -> tuple[str, ...]:
    visit = _visit
    if visit is not None and visit[0] == db_path:
        return visit[1]
    return _slate_keys(assemble_daily_slate(db_path=db_path, K=TODAY_K, lookback_hours=LOOKBACK_HOURS,
                                           policy="analyzed"))


def _scan_candidates(candidates: list[dict], priority: tuple[str, ...]) -> list[dict]:
    by_key = {_candidate_key(cand): cand for cand in candidates}
    return [by_key[key] for key in priority if key in by_key] + [
        cand for cand in candidates[:SCAN_LIMIT] if _candidate_key(cand) not in priority
    ]


def plan(
    candidates: list[dict], reviews: dict[str, Any], skip: Collection[str], *,
    priority: tuple[str, ...] = (), only: set[str] | None = None,
) -> tuple[list[str], int]:
    """``(keys to analyze, eligible results seen)`` with Today priority first."""
    keys: list[str] = []
    ready = eligible_seen = 0
    for cand in _scan_candidates(candidates, priority):
        key = _candidate_key(cand)
        if not key or (cand.get("materialized_zotero_key") or "").strip():
            continue
        entry = review_entry(cand, reviews)
        if entry is not None:
            if recommendation(entry)["eligible"]:
                ready += 1
                eligible_seen += 1
        elif key not in skip and (only is None or key in only):
            keys.append(key)
            ready += 1
        if ready == TARGET_READY:
            break
    return keys, eligible_seen


def _review_provider() -> dict[str, Any]:
    """Describe the current and saved fallback models without a provider call."""
    app = state().app_state
    routing = app.config.llm_routing if app else None
    if routing is None:
        return {"stage": _REVIEW_STAGE, "model": None, "host": None, "fallback": None}
    resolved = resolve_stage(routing, _REVIEW_STAGE)
    fallback = routing.deep_review_fallback
    return {"stage": _REVIEW_STAGE, "model": resolved.model, "host": resolved.provider.host,
            "fallback": {"model": fallback.model, "host": routing.provider_by_name(fallback.provider).host}
            if fallback else None}


def _live_progress() -> dict[str, Any] | None:
    from zotero_summarizer.services.library import deep_review

    active = _active_paper
    if active is None:
        return None
    key, snapshot = active
    job = deep_review.status(key)  # Reads only the in-memory job registry.
    step = (job.get("progress") or {}).get("phase_label") if job["status"] == "running" else None
    return {**snapshot, "step": step} if step else snapshot.copy()


def _review_activity() -> dict[str, Any]:
    from zotero_summarizer.services.library import deep_review

    started = _review_attempt.feed_worker_starts()
    waiting = deep_review._QUEUE.waiting_keys()
    return {
        "waiting": len(waiting),
        "positions": {key: i for i, key in enumerate(waiting, start=1) if key.startswith("feed:")},
        "started": started,
    }


def failure_status(*, db_path: Path, known: dict[str, str] | None = None,
                   transient: dict[str, str] | None = None) -> dict[str, Any]:
    """Preparation status without ranking or review-cache reads."""
    known = _review_failures.active(db_path=db_path, feed_only=True) if known is None else known
    transient = _last_run_errors.copy() if transient is None else transient
    reasons = {**transient, **{key: f"Review failed: {reason}" for key, reason in known.items()}}
    provider = _review_provider()
    common = Counter(reasons.values()).most_common(1)
    reason = common[0][0] if common else None
    if reason is not None and reason.startswith(("The AI model ", "The AI provider ")):
        identity = " at ".join(part for part in (provider["model"], provider["host"]) if part)
        subject = f"The review model ({identity})" if identity else "The review model"
        reason = reason.replace("The AI model", subject, 1).replace("The AI provider", subject, 1)
        reason = reason.replace(" Retry.", " Retry later.", 1)
    running = _latch.is_running()
    return {"running": running, "failed": len(reasons), "reason": reason, "provider": provider,
            "review_failures": known, "progress": _live_progress() if running else None,
            "review_activity": _review_activity()}


def status(db_path: Path) -> dict[str, Any]:
    """Count usable and missing reviews in the plan and surface cooling-down keys."""
    from zotero_summarizer.services.library import deep_review

    candidates = ranked_unhandled_candidates(db_path, lookback_hours=LOOKBACK_HOURS)
    priority = _priority_keys(db_path) if candidates else ()
    reviews = deep_review.current_reviews()
    missing = {_candidate_key(cand) for cand in _scan_candidates(candidates, priority)
               if not (cand.get("materialized_zotero_key") or "").strip() and review_entry(cand, reviews) is None}
    known = _review_failures.active(missing, db_path=db_path)
    keys, ready = plan(candidates, reviews, known, priority=priority)
    transient = {key: reason for key, reason in _last_run_errors.copy().items() if key in missing}
    return {**failure_status(db_path=db_path, known=known, transient=transient), "ready": ready, "left": len(keys)}


def _candidate_key(cand: dict) -> str:
    return (cand.get("stable_feed_key") or "").strip()


def start(db_path: Path, *, limit: int, retry_failed: bool = False) -> bool:
    """Start a bounded run; an explicit retry only considers previously failed keys."""
    if limit <= 0 or not _latch.try_start():
        return False
    only = set(_last_run_errors) if retry_failed else None
    if retry_failed and not only:
        _latch.finish()
        return False
    run_in_background(lambda: _run(db_path, limit, only=only), name="today-preparation")
    return True


def schedule_on_startup(
    db_path: Path, *, limit: int, delay: float = STARTUP_DELAY_SECONDS, after: Callable[[], None] | None = None,
) -> bool:
    """After startup imports, prepare all priority papers before launching prewarm."""
    if limit <= 0:
        return False

    def _start() -> None:
        try:
            for _ in range(_STARTUP_LATCH_POLLS):
                if _latch.try_start():
                    _run(db_path, limit, startup=True)
                    return
                time.sleep(_POLL_SECONDS)
            LOGGER.info("startup Today preparation deferred: another run is still active")
        except Exception:  # noqa: BLE001 — background-timer boundary; the next tick retries
            LOGGER.exception("startup Today preparation failed")
        finally:
            if after is not None:
                after()

    timer = threading.Timer(delay, _start)
    timer.daemon = True
    timer.start()
    return True


def _run(db_path: Path, limit: int, *, only: set[str] | None = None, startup: bool = False) -> None:
    global _active_paper
    error = None
    try:
        from zotero_summarizer.services.library import deep_review

        _last_run_errors.clear()
        with request_memo():
            cands = ranked_unhandled_candidates(db_path, lookback_hours=LOOKBACK_HOURS)
            priority = _priority_keys(db_path) if cands else ()
            reviews = deep_review.current_reviews()
        titles = {_candidate_key(cand): cand.get("title") for cand in _scan_candidates(cands, priority)}
        running = {key for key in titles if key and deep_review.status(key)["status"] == "running"}
        cooling_down = _review_failures.active(titles.keys(), db_path=db_path)
        planned, _ = plan(cands, reviews, running | cooling_down.keys(), priority=priority, only=only)
        keys = planned[:max(limit, sum(key in priority for key in planned)) if startup else limit]
        counts: Counter[str] = Counter()
        durations: list[float] = []
        for index, key in enumerate(keys, start=1):
            if (deep_review.status(key)["status"] == "running" or deep_review.get_current_review(key) is not None
                    or key in _review_failures.active({key}, db_path=db_path)):
                continue  # Another worker may have finished since we planned this run.
            started = time.monotonic()
            _active_paper = key, {"total": len(keys), "index": index, "title": titles.get(key) or None,
                                  "started_at": now_iso(), "avg_seconds": fmean(durations) if durations else None}
            try:
                outcome, reason = _prepare_one(db_path, key)
            except Exception:  # noqa: BLE001 — per-paper boundary; the run continues
                LOGGER.exception("today preparation failed key=%s", key)
                outcome, reason = "failed", _REVIEW_FAILED
            if reason is not None:
                _last_run_errors[key] = reason
            counts[outcome] += 1
            durations.append(time.monotonic() - started)
        LOGGER.info("today preparation: planned=%d %s", len(keys), dict(counts))
    except Exception as exc:  # noqa: BLE001 — background-thread boundary
        LOGGER.exception("today preparation run failed")
        error = f"{type(exc).__name__}: {exc}"
    finally:
        _active_paper = None
        _latch.finish(error)


def _failure_reason(job: dict[str, Any]) -> str | None:
    from zotero_summarizer.services.library._deep_review_errors import _provider_recovery

    # The raw job error can include the endpoint URL or the response body.
    diagnostic = job.get("diagnostic") or {}
    if diagnostic.get("code") == "review_provider_unavailable":
        return _provider_recovery(diagnostic.get("reason_code", ""), diagnostic.get("http_status")) or _REVIEW_FAILED
    if diagnostic.get("code") == "digest_source_rejected":
        return None  # The worker recorded the typed reason with its input identity.
    return _REVIEW_FAILED


def _prepare_one(db_path: Path, key: str) -> tuple[str, str | None]:
    """Acquire headlessly, review on the existing worker, wait, classify the result."""
    from zotero_summarizer.services.library import _pdf_acquire, deep_review
    from zotero_summarizer.services.library.app_library_reader import AppLibraryReader
    from zotero_summarizer.services.library.review_eligibility import usable_review

    reader = AppLibraryReader(db_path)
    detail = reader.get_item_detail(key)
    if detail is None:
        return "failed", _REVIEW_FAILED
    headless = bool(state().app_state.config.university_access.headless)
    acquired = _pdf_acquire.acquire_pdf_for(
        key, detail, allow_headed_fallback=False, allow_browser=headless)
    overrides = {key: acquired.as_override()} if acquired.path is not None and not acquired.web_article else None
    deep_review.start(item_keys=[key], pdf_overrides=overrides, reader=reader, background=True)
    while (job := deep_review.status(key))["status"] == "running":
        time.sleep(_POLL_SECONDS)
    if job["status"] == "error":
        return "failed", _failure_reason(job)
    entry = deep_review.get_current_review(key)
    if entry is not None and entry.get("needs_pdf"):
        return "unavailable", None
    return ("reviewed", None) if usable_review(entry) else ("failed", _REVIEW_FAILED)


__all__ = ["LOOKBACK_HOURS", "SCAN_LIMIT", "TARGET_READY", "TODAY_K", "failure_status", "plan", "remember_slate",
           "schedule_on_startup", "start", "status"]
