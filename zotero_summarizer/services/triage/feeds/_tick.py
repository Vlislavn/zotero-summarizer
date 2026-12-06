"""feeds: one daemon tick — triage K unread items, mark read, side-work.

The primary daemon iteration: round-robin pick, dedup, classifier gate, LLM
triage, record decisions, mark read in Zotero, resolve due outcomes, and fire
daily selection when due. Each phase lives in :mod:`_tick_phases`; this module
is the thin orchestrator that sequences them.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from zotero_summarizer.integrations.zotero_read import ZoteroReader
from zotero_summarizer.integrations.zotero_write import ZoteroWriter
from zotero_summarizer.storage import feeds as feeds_storage
from zotero_summarizer.services.triage.feeds._common import (
    LOGGER,
    DaemonTickReport,
    TriagedCandidate,
    _load_config,
    _shim_refusal_code,
    _tick_lock,
)
from zotero_summarizer.services.triage.feeds._gate import (
    _apply_classifier_gate,
    _maybe_schedule_gate_retrain,
)
from zotero_summarizer.services.triage.feeds._outcomes import _resolve_due_outcomes
from zotero_summarizer.services.triage.feeds._tick_dedup import (
    dedup_against_library,
    dedup_against_processed,
)
from zotero_summarizer.services.triage.feeds._tick_phases import (
    _TickResults,
    mark_processed_read,
    pick_and_log,
    prepare_unprocessed,
    record_tick_decisions,
    run_triage_stage,
)
from zotero_summarizer.services.triage.feeds._rescue import recover_abstractless_rescues
from zotero_summarizer.services.triage.feeds._rescue_l1 import (
    recover_abstractless_l1_candidates,
)
from zotero_summarizer.services.triage.feeds._tick_setup import resolve_tick_adapters
from zotero_summarizer.services.triage.feeds._zotero_readsync import sync_zotero_read_state


@dataclass(frozen=True)
class _TickFlags:
    dedup_enabled: bool
    processed_dedup_enabled: bool
    mark_processed_as_read: bool
    zotero_read_sync: bool
    outcome_check_per_tick: int
    exclude_feed_names: set[str]


def _resolve_tick_flags(feeds_cfg: dict[str, Any]) -> _TickFlags:
    """Derive the per-tick dedup / mark-read / outcome flags from feeds config.

    ``dedup_against_processed`` defaults to the library-dedup flag (so a config
    that turned off duplicate protection stays off) but is independently
    switchable — ``None`` (the ``FeedsConfig`` default) means "follow". Non-paper
    feeds (e.g. GitHub releases) the user marked not-scholarly never enter
    triage (so never get materialised/scored)."""
    dedup_enabled = bool(feeds_cfg.get("dedup_against_library", True))
    processed_dedup_raw = feeds_cfg.get("dedup_against_processed")
    return _TickFlags(
        dedup_enabled=dedup_enabled,
        processed_dedup_enabled=dedup_enabled if processed_dedup_raw is None else bool(processed_dedup_raw),
        mark_processed_as_read=bool(feeds_cfg.get("mark_processed_as_read", True)),
        zotero_read_sync=bool(feeds_cfg.get("zotero_read_sync", True)),
        outcome_check_per_tick=int(feeds_cfg.get("outcome_check_per_tick", 3)),
        exclude_feed_names={
            str(name).strip().casefold()
            for name in (feeds_cfg.get("exclude_feeds") or [])
            if str(name).strip()
        },
    )




def _maybe_refresh_app_rss(reader: ZoteroReader, feeds_cfg: dict[str, Any], tick_id: str) -> None:
    """Refresh app-RSS feeds in place before picking, when the reader supports it.

    Keys are the flat ``FeedsConfig`` fields (the nested ``startup_refresh``/
    ``refresh`` dicts were unset everywhere and are gone). The refresh itself
    rotates least-recently-fetched-first, so a bounded pass covers every
    enabled feed across successive ticks."""
    if hasattr(reader, "refresh_feeds"):
        max_feeds = int(feeds_cfg.get("max_feeds_per_pass", 10))
        backfill_days = int(feeds_cfg.get("backfill_days", 7))
        max_pages = int(feeds_cfg.get("max_pages_per_feed", 10))
        timeout = float(feeds_cfg.get("per_feed_timeout_secs", 10.0))
        refreshed = reader.refresh_feeds(
            max_feeds=max_feeds,
            backfill_days=backfill_days,
            max_pages_per_feed=max_pages,
            per_feed_timeout=timeout,
        )
        LOGGER.info("[%s] app RSS refresh: %s", tick_id, refreshed)


def _maybe_rescue_l1(
    triaged_results: list[tuple[dict[str, Any], TriagedCandidate]],
    tick_id: str,
    gate_only: bool,
) -> list[tuple[dict[str, Any], TriagedCandidate]]:
    """Acquire-before-score for L1-hide candidates (G10); no-op in gate_only (no LLM)."""
    if not gate_only:
        from zotero_summarizer.services.library import quality_gate
        try:
            policy = quality_gate.gate_policy()
            if policy.tick_enabled:
                triaged_results, _n_rescued = recover_abstractless_l1_candidates(
                    triaged_results, tick_id=tick_id, llm_floor=policy.llm_floor,
                )
        except (ValueError, AttributeError, OSError) as exc:  # config/I/O only — bugs propagate
            LOGGER.warning("[%s] recover-abstract-l1 skipped: %s", tick_id, exc)
    return triaged_results


def _auto_prepare_today(tick_id: str) -> None:
    """Start background Today preparation (``today_preparation``): analyze up to
    ``quality_review.auto_on_tick_k`` new top-ranked feed papers in place, without a
    Zotero write. 0 disables; a run already in progress is left alone. Daemon-tick
    boundary: a failure is logged, never crashes the tick."""
    config = _load_config()
    k = int((config.get("quality_review") or {}).get("auto_on_tick_k") or 0)
    if k <= 0:
        return
    try:
        from zotero_summarizer.services._common import settings
        from zotero_summarizer.services.triage import today_preparation

        if today_preparation.start(settings().triage_db_path, limit=k):
            LOGGER.info("[%s] today preparation started (limit=%d)", tick_id, k)
    except Exception:
        LOGGER.exception("[%s] today preparation start failed", tick_id)


_RENDER_RETRY_AFTER_SECONDS = 6 * 3600


def _failed_recently(state: dict[str, Any] | None) -> bool:
    """True when the stored brief build ended in an error less than six hours ago."""
    if not state or state.get("status") != "error":
        return False
    try:
        finished = datetime.fromisoformat(str(state.get("completed_at")).replace("Z", "+00:00"))
    except ValueError:
        return False
    return (datetime.now(timezone.utc) - finished).total_seconds() < _RENDER_RETRY_AFTER_SECONDS


def _auto_render_slate(tick_id: str) -> None:
    """Build the full paper brief (presentation HTML / audit JSON / figures) for the
    TOP-``render_on_tick_k`` Today feed papers, so a top feed paper opens with the same brief
    as a library item. Renders only keys with a current review contract (so the
    brief folds the cached review in, after Today preparation published it, never racing it)
    and NOT already rendered. Reuses ``paper_render.start_build`` (its own pool + single-flight;
    the PDF is a cache hit from the review, and the digest is cached → NO extra LLM). Resolves
    the feed key via the key-aware reader (``resolve_reader_for_key``).
    Gated by ``quality_review.render_on_tick_k`` (0 disables). Daemon-tick boundary: a failure is
    logged, never crashes the tick."""
    config = _load_config()
    k = int((config.get("quality_review") or {}).get("render_on_tick_k") or 0)
    if k <= 0:
        return
    try:
        from zotero_summarizer.services._common import settings
        from zotero_summarizer.services.model.quality_flags import rank_quality_first_enabled
        from zotero_summarizer.services.library import deep_review, paper_render
        from zotero_summarizer.services.triage.daily_select import assemble_daily_slate

        db_path = settings().triage_db_path
        slate = assemble_daily_slate(db_path=db_path, K=max(k, 5), quality_first=rank_quality_first_enabled())  # explicit arm — a daemon merge must never claim the day's interleave_log (README)
        reviewed = deep_review.current_review_keys()
        # Top-K by composite rank, restricted to reviewed feed keys (so the brief has the
        # review folded in). slate.papers is role-grouped, so sort by composite_score.
        ranked = sorted(
            (p for p in slate.papers if p.stable_feed_key and p.stable_feed_key in reviewed),
            key=lambda p: p.composite_score, reverse=True,
        )
        submitted = 0
        for paper in ranked[:k]:
            state = paper_render._read_state(paper.stable_feed_key)
            if state is not None and state.get("status") == "completed":
                continue  # already rendered — skip (self-heals a failed/missing one)
            if _failed_recently(state):
                continue  # a bot page or bad source stays bad for hours; do not re-acquire it every tick
            paper_render.start_build(paper.stable_feed_key, allow_acquire_missing=True)
            submitted += 1
        if submitted:
            LOGGER.info("[%s] auto-render: submitted %d top feed paper(s)", tick_id, submitted)
    except Exception:
        LOGGER.exception("[%s] auto-render submit failed", tick_id)


def _auto_generate_cards(tick_id: str) -> None:
    """Start background Today AI-card generation (Todo #92) for the top-ranked feed
    papers, ahead of the owner's visit. Gated by processing-boundary consent and all
    card spend guards; never blocks the tick. Daemon-tick boundary: a failure is
    logged, never crashes the tick."""
    try:
        from zotero_summarizer.services._common import settings
        from zotero_summarizer.services.card import background as card_background

        if card_background.start(settings().triage_db_path):
            LOGGER.info("[%s] card generation started", tick_id)
    except Exception:
        LOGGER.exception("[%s] card generation start failed", tick_id)


def _maybe_auto_quality_gate(tick_id: str, dry_run: bool) -> None:
    """Write auto-quality labels only in hide mode, never in dry runs."""
    if not dry_run:
        try:
            from zotero_summarizer.services.library import quality_gate
            hidden = quality_gate.fire_full()
            if hidden:
                LOGGER.info("[%s] auto quality-gate hid %d bad-quality row(s)", tick_id, hidden)
        except Exception:
            LOGGER.exception("[%s] auto quality-gate fire_full failed", tick_id)


def run_today_post_stages(tick_id: str) -> None:
    """Use the current Today pool, independent of the tick's fetched items."""
    from zotero_summarizer.services._common import settings
    from zotero_summarizer.services.triage import today_evidence

    _auto_prepare_today(tick_id)
    today_evidence.start(settings().triage_db_path)
    _auto_render_slate(tick_id)
    _auto_generate_cards(tick_id)
    _maybe_auto_quality_gate(tick_id, dry_run=False)


@_tick_lock()
def run_daemon_tick(
    *,
    reader: ZoteroReader | None = None,
    writer: ZoteroWriter | None = None,
    feed_library_ids: list[int] | None = None,
    batch_size: int | None = None,
    dry_run: bool = False,
    review_mode: bool | None = None,
    gate_only: bool = False,
    triage_llm: Any | None = None,
    refresh_app_rss: bool = True,
    defer_today: bool = False,
    on_pick: Callable[[int | None], None] | None = None,
) -> DaemonTickReport:
    """Score a feed pass; dry-run preserves decisions, read state and subscriptions.

    None means all unread; the CLI/daemon supply their configured finite batch.
    The service lock covers selection through persistence for every caller.
    Gate-only defaults to review mode unless explicitly overridden. A backlog
    drain can reuse the refreshed pool and defer Today work until scoring ends.
    """
    if batch_size is not None and batch_size <= 0:
        raise ValueError("batch_size must be positive or None")
    if review_mode is None:
        review_mode = bool(gate_only)
    started = time.perf_counter()
    tick_id = feeds_storage.new_run_id(prefix="tick")
    feeds_cfg = _load_config()["feeds"]
    flags = _resolve_tick_flags(feeds_cfg)
    reader, writer, zotero_reader = resolve_tick_adapters(reader, writer, tick_id=tick_id)
    if not dry_run and refresh_app_rss:
        _maybe_refresh_app_rss(reader, feeds_cfg, tick_id)
    raw = pick_and_log(
        reader, batch_size=batch_size, feed_library_ids=feed_library_ids,
        exclude_feed_names=flags.exclude_feed_names, tick_id=tick_id, on_pick=on_pick,
    )
    unprocessed, skipped, stale_to_mark = prepare_unprocessed(raw, tick_id=tick_id, dry_run=dry_run)
    unprocessed, processed_dupes = dedup_against_processed(
        unprocessed, tick_id=tick_id, enabled=flags.processed_dedup_enabled,
    )
    to_triage, library_dupes = dedup_against_library(
        unprocessed, reader=zotero_reader, tick_id=tick_id, enabled=flags.dedup_enabled,
    )
    if not dry_run:
        _maybe_schedule_gate_retrain(tick_id)
    to_triage, gate_rejected = _apply_classifier_gate(tick_id, to_triage, gate_only=gate_only)
    rescued = []
    if not gate_only:
        rescued, gate_rejected = recover_abstractless_rescues(gate_rejected, tick_id=tick_id)
    triaged, fast_rejected, errors, fatal = run_triage_stage(
        to_triage, tick_id=tick_id, gate_only=gate_only, triage_llm=triage_llm,
    )
    triaged = _maybe_rescue_l1(rescued + triaged, tick_id, gate_only)
    results = _TickResults(triaged=triaged, fast_rejected=fast_rejected, errors=errors,
                           gate_rejected=gate_rejected, library_skipped=library_dupes,
                           processed_dup_skipped=processed_dupes)
    shim_codes = [code for _, error in errors if (code := _shim_refusal_code(error))]
    report = DaemonTickReport(
        tick_id=tick_id, fetched=len(raw), skipped_already_processed=skipped,
        skipped_processed_dedup=len(processed_dupes), skipped_library_dedup=len(library_dupes),
        triaged=len(triaged), fast_rejected=len(fast_rejected), gate_rejected=len(gate_rejected),
        scored=len(triaged) + len(fast_rejected) + sum(pred is not None for _, pred in gate_rejected),
        errors=len(errors), fatal_llm_error=fatal, marked_read=0, outcomes_resolved=0,
        shim_refusals=len(shim_codes), shim_refusal_code=next(iter(shim_codes), None),
    )
    if not dry_run:
        record_tick_decisions(results, tick_id=tick_id, review_mode=review_mode)
        if flags.mark_processed_as_read and not review_mode:
            report.marked_read = mark_processed_read(results, stale_to_mark, writer=writer, tick_id=tick_id)
        if flags.zotero_read_sync and not review_mode:
            sync_zotero_read_state(zotero_reader=zotero_reader, writer=writer, tick_id=tick_id)
        if flags.outcome_check_per_tick > 0 and zotero_reader is not None:
            report.outcomes_resolved = _resolve_due_outcomes(reader=zotero_reader, limit=flags.outcome_check_per_tick)
    if report.shim_refusal_code:
        LOGGER.warning("[%s] shim unavailable: %s", tick_id, report.shim_refusal_code)
    # Only the explicit reviewed Add path may materialize a feed candidate.
    # Today preparation analyzes top feed papers in place, without Zotero writes.
    if not dry_run and not defer_today:
        run_today_post_stages(tick_id)
    report.elapsed_seconds = time.perf_counter() - started
    LOGGER.info("[%s] tick done: %s", tick_id, report.as_dict())
    return report
