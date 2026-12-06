"""Explicit goal-board enrichment for an already reviewed PDF; no review or acquisition."""
from __future__ import annotations

import logging
import threading
from typing import Any

from zotero_summarizer.services._common import state
from zotero_summarizer.services.library import (
    _deep_review_progress, _digest_audit, _digest_audit_export, _flight, _paper_body, _paper_goal_summaries,
    _paper_pdf, _paper_read_pdf, _review_attempt, _review_cache, _review_section_overlay, deep_review,
)
from zotero_summarizer.services.library._review_identity import _source_sha
from zotero_summarizer.services.library.review_eligibility import same_pdf_entry
from zotero_summarizer.services.llm import factory
from zotero_summarizer.services.llm.concurrency import deep_review_sub_concurrency
from zotero_summarizer.services.zotero.generated_notes import stage_current_digest

LOGGER = logging.getLogger(__name__)
_LOCK = threading.Lock()
_JOBS: dict[str, dict[str, str]] = {}


def _status(name: str, reason: str = "") -> dict[str, str]:
    return {"status": name, "reason": reason}


def _generate(app: Any, entry: dict[str, Any], goals: list[str], config: Any, provider: Any, *, item_key: str) -> dict[str, Any]:
    identity = entry["review_identity"]
    path = _paper_pdf.allowed_path(identity["source_path"])
    if not path.is_file() or _source_sha(str(path)) != identity["source_sha256"]:
        raise ValueError("The reviewed PDF changed or is missing")
    body, _ = _paper_body.extract_body(app.pdf_extractor, path)
    if not body.strip():
        raise ValueError("The reviewed PDF has no readable text")
    qr = config.quality_review
    sections = _paper_read_pdf.extract_pdf_content(path, use_docling=qr.use_docling).get("sections") or []
    llm = factory.resolve_stage_client(app, "deep_review", enable_thinking=False)
    concurrency = deep_review_sub_concurrency(provider)
    with _review_attempt.Attempt() as attempt:
        _review_attempt.bind_paper(item_key, body)
        templates = (_paper_goal_summaries._DEFAULT_GOAL_FACET_PROMPT, _paper_goal_summaries._BATCHED_GOAL_PROMPT)
        board = [goal.model_dump() for goal in _paper_goal_summaries.summarize_for_goals(
            goals=goals, sections=sections, full_text=body,
            llm=_review_attempt.observed_client(llm, "goals", journal_template=templates),
            batch=bool(getattr(provider, "lean_deep_review", False) and qr.batch_goal_summaries),
            sub_concurrency=concurrency,
        )]
        if not board or _source_sha(str(path)) != identity["source_sha256"]:
            _review_attempt.journal_rule('goals', lambda: {'status': 'rejected', 'reason': 'empty_or_source_changed'})
            raise ValueError("Goal board is empty or the reviewed PDF changed")
        _review_attempt.journal_rule('goals', lambda: {'status': 'retained', 'goals': [
            {field: goal[field] for field in ('relevant', 'retrieval_state', 'abstained', 'score')} for goal in board
        ]})
    LOGGER.info("Goal board timings: %s", attempt.timings())
    updated = {**entry, "goal_summaries": board}
    overlay = entry.get("section_overlay")
    if overlay:
        goal_overlay = _review_section_overlay.build_section_overlay(sections, None, board)
        if goal_overlay["sections"] == overlay.get("sections"):
            updated["section_overlay"] = {**overlay, "goals": goal_overlay["goals"]}
    return _digest_audit.bind_cached_audit(updated)


def _build(item_key: str, entry: dict[str, Any], revision: str | None, goals: list[str]) -> None:
    result = _status("error", "could_not_build")
    try:
        app = state()
        updated = _generate(app, entry, goals, app.app_state.config, app.resolve_stage_provider("deep_review"), item_key=item_key)
        with _review_cache.review_publication_lock():
            if _review_cache.publication_snapshot(item_key) != (entry, revision):
                result = _status("error", "review_changed")
            else:
                _review_cache._write_one(item_key, updated)
                result = _status("ready")
                if revision:
                    stage_current_digest(item_key, replaces=(entry, revision))
    except Exception as exc:  # noqa: BLE001 — job boundary; do not expose source paths or provider errors
        name = "Pending note refresh" if result["status"] == "ready" else "Goal board"
        LOGGER.warning("%s for %s failed: %s", name, item_key, exc)
    finally:
        with _LOCK:
            _JOBS[item_key] = result
            _deep_review_progress.trim_finished(_JOBS, 12)


def request(item_key: str, *, start: bool = False) -> dict[str, str]:
    """GET only reports state. POST starts at most one goal job, or returns saved state."""
    with _LOCK:
        job = _JOBS.get(item_key)
        if not start or (job and job["status"] == "running"):
            return job or _status("idle")
        with _review_cache.review_publication_lock():
            entry, revision = _review_cache.publication_snapshot(item_key)
        if not same_pdf_entry(_review_cache._project_usable(entry, item_key)):
            return _status("error", "review_needed")
        if entry.get("goal_summaries"):
            return _status("ready")
        identity = entry["review_identity"]
        # Only rebind a valid receipt; adding a board must never repair a disputed audit.
        if entry.get("verification_audit") and _digest_audit_export.retained_audit_status(
            entry, current_identity=identity, older_rules_ok=True,
        )[0] != "available":
            return _status("error", "review_needed")
        app = state()
        goals = [goal for goal in app.app_state.config.research_goals if goal.strip()]
        if not goals:
            return _status("error", "no_goals")
        provider = app.resolve_stage_provider("deep_review")
        if any(job["status"] == "running" for job in _JOBS.values()) or (
            getattr(provider, "is_local", False) and deep_review.status()["status"] == "running"
        ):
            return _status("error", "busy")
        _JOBS[item_key] = _status("running")
        try:
            _flight.run_in_background(lambda: _build(item_key, entry, revision, goals), name="goal-board")
        except RuntimeError as exc:
            LOGGER.warning("Could not start goal board for %s: %s", item_key, exc)
            _JOBS.pop(item_key)
            return _status("error", "could_not_build")
        return _JOBS[item_key]
