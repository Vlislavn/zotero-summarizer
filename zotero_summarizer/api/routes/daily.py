""""Today" tab endpoints.

- ``GET  /api/daily``                — assemble the daily slate
- ``POST /api/daily/triage-backlog`` — drain the un-triaged backlog (remote model)
- ``GET  /api/daily/triage-status``  — poll the backlog drain and preparation failures
- ``POST /api/daily/retry-preparation`` — retry failed Today preparation papers
- ``POST /api/daily/rescore-slate``  — re-score the current slate in place (gate upgrade)
- ``POST /api/daily/add-to-library`` — materialize cards into Zotero Inbox (positive label)
- ``POST /api/daily/trash``          — record dont_read (negative label) + mark read
- ``POST /api/daily/verdict``        — record a must/should/could/don't card label
- ``POST /api/daily/role-verdict``   — record a per-card worth/waste rating (rehydrated by GET /api/daily)
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Annotated, Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from zotero_summarizer.api.errors import APIError
from zotero_summarizer.api.routes._daily_events import router as events_router
from zotero_summarizer.api.routes._daily_members import router as members_router
from zotero_summarizer.api.routes._daily_verdict import router as verdict_router
from zotero_summarizer.runtime import request_memo
from zotero_summarizer.services.card import card
from zotero_summarizer.services.triage import (
    daily_actions, daily_select, gate_audit, today_evidence, today_exposure, today_preparation,
)
from zotero_summarizer.services._common import settings as get_settings
from zotero_summarizer.storage import repositories


router = APIRouter()
router.include_router(members_router)
router.include_router(events_router)
router.include_router(verdict_router)

# ---------------------------------------------------------------------------
# Request bodies
# ---------------------------------------------------------------------------
class RoleVerdictRequest(BaseModel):
    # Bug-fix Phase 1.18 Step 4: item_key for feed papers is the live
    # arxiv URL (``http://arxiv.org/abs/...``) which contains ``/``. Path
    # parameters can't carry slashes — encoded ``%2F`` ASGI servers
    # interpret as literal ``/`` and the FastAPI route fails to match
    # (HTTP 405). Carry the key in the body instead so any string works.
    item_key: str | None = Field(
        default=None,
        description=(
            "Item key the verdict applies to. Required when posting to "
            "/api/daily/role-verdict; ignored when the legacy path-based "
            "route is used (path wins)."
        ),
    )
    role: str = Field(..., description="Role slot the paper occupied in the slate.")
    verdict: str = Field(
        ...,
        description="One of: worth | waste | unknown.",
    )
    composite_score: float | None = Field(
        default=None, description="Composite score at the time of display."
    )
    surprise_score: float | None = Field(
        default=None, description="Surprise score at the time of display."
    )
    corpus_affinity: float | None = Field(
        default=None, description="Corpus affinity at the time of display."
    )


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


def _db_path():
    return get_settings().triage_db_path


def _slate_to_payload(slate: daily_select.DailySlate) -> dict[str, Any]:
    payload = asdict(slate)
    payload.pop("exposure_teams")  # team attribution is for the local log, not the browser
    return payload


def _attach_saved_verdicts(papers: list[dict[str, Any]]) -> None:
    """Overlay each card's previously-saved verdict + label onto the payload.

    Without this the Today UI loses its selection state on every reload (the
    React state is session-only), so a saved must/should/could/don't and a
    worth/waste rating both vanish from the screen even though they persist
    in the DB. Adds ``role_value_verdict`` (worth|waste|unknown) and
    ``user_priority`` (must_read|…|dont_read) so the frontend can rehydrate.
    """
    if not papers:
        return
    db = _db_path()
    item_keys = [str(p.get("item_key") or "") for p in papers]
    pks = [int(p["item_id"]) for p in papers if isinstance(p.get("item_id"), int)]
    role_verdicts = repositories.get_role_verdicts_by_keys(db, item_keys)
    label_priorities = repositories.get_label_priorities_by_pks(db, pks)
    for paper in papers:
        paper["role_value_verdict"] = role_verdicts.get(str(paper.get("item_key") or ""))
        paper["user_priority"] = label_priorities.get(paper.get("item_id"))


async def get_daily(K: int = 5, lookback_hours: int = 168, older: bool = False) -> dict[str, Any]:
    """Return up to K active members and the frozen browse order for the selected window."""
    if not (5 <= K <= 20):
        raise APIError(
            error="validation_error",
            message=f"K must be between 5 and 20 inclusive; got {K}",
            status_code=422,
        )
    if not (24 <= lookback_hours <= 720):
        raise APIError(
            error="validation_error",
            message=(
                f"lookback_hours must be between 24 and 720 inclusive; got {lookback_hours}"
            ),
            status_code=422,
        )
    with request_memo():  # review identity and the unhandled pool are shared within the request
        db = _db_path()
        now = datetime.now(timezone.utc)
        slate_id = today_exposure.new_slate_id()
        slate = await asyncio.to_thread(
            daily_select.assemble_daily_slate, db_path=db, K=K,
            lookback_hours=lookback_hours, policy="analyzed", now=now, older=older, slate_id=slate_id,
        )
        payload = _slate_to_payload(slate)
        # Intentional write (owner-approved Today exposure log): every GET is one visit, logged with a
        # fresh slate_id that the browser adopts; the exploration day limit reads this log back.
        payload["slate_id"] = await asyncio.to_thread(
            today_exposure.record_slate, payload, k=K, slate_id=slate_id,
            day=now.astimezone().date().isoformat(), teams=slate.exposure_teams,
        )
        pending = payload["unreviewed"]
        if pending:
            preview, bullets = await asyncio.to_thread(card.cached_preview, [p["stable_feed_key"] for p in pending if p["stable_feed_key"]])
            payload["card_preview"] = preview
            for paper in pending:
                paper["bullets"] = bullets.get(paper["stable_feed_key"], [])
        if not older and K == today_preparation.TODAY_K and lookback_hours == today_preparation.LOOKBACK_HOURS:
            today_preparation.remember_slate(db, slate)
        payload["preparation"] = await asyncio.to_thread(today_preparation.status, db)
        await asyncio.to_thread(_attach_saved_verdicts, payload["papers"])
        payload["funnel"].update(await asyncio.to_thread(daily_select.today_feed_counts, _db_path(), now=now))
        payload["awaiting_review_total"] = payload["funnel"].get("pool_total", 0)
    keys = [paper.stable_feed_key for paper in (*slate.papers, *slate.overflow, *slate.unreviewed)
            if paper.stable_feed_key]
    payload.update(await asyncio.to_thread(today_evidence.status, _db_path(), keys))
    payload["showing"] = len(payload["papers"])
    return payload


async def get_daily_evidence(keys: str = "") -> dict[str, Any]:
    """Poll cached evidence and run counts without assembling or recording another slate."""
    if len(keys) > 32768 or keys.count(",") >= 500:
        raise APIError(error="validation_error", message="Too many evidence keys", status_code=422)
    batch = list(dict.fromkeys(key.strip() for key in keys.split(",") if key.strip()))
    return await asyncio.to_thread(today_evidence.status, _db_path(), batch)


async def run_daily_evidence() -> dict[str, bool]:
    return {"started": today_evidence.start(_db_path())}


async def submit_role_verdict(item_key: str, body: RoleVerdictRequest) -> dict[str, Any]:
    """Record one user verdict on whether a slot was worth their attention.

    Legacy path-parameter form. The path key wins over any value in the
    body; new clients should POST to ``/api/daily/role-verdict`` and
    pass ``item_key`` in the body so URL-shaped keys work.
    """
    safe_item_key = (item_key or "").strip()
    if not safe_item_key:
        raise APIError(
            error="validation_error",
            message="item_key path parameter is required",
            status_code=422,
        )
    return await _record_role_verdict(safe_item_key, body)


async def submit_role_verdict_body(body: RoleVerdictRequest) -> dict[str, Any]:
    """Record a role verdict using item_key from the request body.

    Avoids path-parameter encoding issues for URL-shaped item keys
    (feed papers use ``http://arxiv.org/abs/…`` as item_key).
    """
    safe_item_key = (body.item_key or "").strip()
    if not safe_item_key:
        raise APIError(
            error="validation_error",
            message="item_key body field is required",
            status_code=422,
        )
    return await _record_role_verdict(safe_item_key, body)


async def _record_role_verdict(item_key: str, body: RoleVerdictRequest) -> dict[str, Any]:
    """Shared insert path for both verdict routes. The ``ValueError``
    re-raise narrows storage-layer validation errors (e.g. unknown role)
    into the 422 the API contract documents — every other exception
    propagates."""
    try:
        new_id = await asyncio.to_thread(
            repositories.insert_role_value_verdict,
            _db_path(),
            item_key=item_key,
            role=body.role,
            verdict=body.verdict,
            composite_score=body.composite_score,
            surprise_score=body.surprise_score,
            corpus_affinity=body.corpus_affinity,
        )
    except ValueError as exc:
        raise APIError(
            error="validation_error", message=str(exc), status_code=422,
        ) from exc
    return {"id": new_id}


# ---------------------------------------------------------------------------
# Backlog triage (drain the un-triaged feed backlog via the custom remote provider)
# ---------------------------------------------------------------------------


async def trigger_triage_backlog() -> dict[str, Any]:
    """Start a background drain of the un-triaged feed backlog.

    Scoring uses the configured **backlog** stage provider/model
    (``goals.yaml: llm_routing.backlog``); the gate fast-rejects the obvious
    non-matches for free first. Returns immediately; the client polls
    ``GET /api/daily/triage-status``. If a drain is already running, this
    is a no-op that reports the in-flight status.

    Fail-fast: the default (gate-only) drain MANDATORILY needs a live classifier
    gate. ``readiness.require`` returns a ``503`` with the real reason (e.g.
    "lightgbm not installed") instead of starting a doomed background spin that
    re-fetches the same batch forever and looks like "nothing happened".
    """
    from zotero_summarizer.services import readiness
    from zotero_summarizer.services._common import state
    from zotero_summarizer.services.triage import triage_backlog

    gate_only = bool(state().app_state.config.classifier_gate.bulk_drain_gate_only)
    if gate_only:
        readiness.require("classifier_gate")
    started = triage_backlog.start_drain()
    return {"started": started, "status": triage_backlog.status()}


async def get_triage_status() -> dict[str, Any]:
    """Poll backlog drain and preparation without ranking a slate."""
    from zotero_summarizer.services.triage import triage_backlog
    cached = await asyncio.to_thread(today_evidence.status, _db_path(), [])
    preparation = await asyncio.to_thread(today_preparation.failure_status, db_path=_db_path())
    return {**triage_backlog.status(), "preparation": preparation,
            "evidence_run": cached["evidence_run"]}


async def retry_preparation() -> dict[str, bool]:
    """Retry this process's failed papers without starting a second preparation run."""
    from zotero_summarizer.services._common import state

    holder = state().app_state
    limit = holder.config.quality_review.auto_on_tick_k if holder else 0
    return {"started": today_preparation.start(_db_path(), limit=limit, retry_failed=True)}


async def rescore_slate() -> dict[str, Any]:
    """Re-score the current Today slate IN PLACE with the loaded gate.

    Use after a gate upgrade (e.g. a new model artifact) so the items already
    on Today reflect the new scores. Updates only the gate-derived fields —
    never a card's decision or read status, so nothing already handled is
    re-surfaced. Reads the LIVE in-memory gate, so restart the server first if
    you trained a new artifact with an unchanged golden-CSV sha.
    """
    from zotero_summarizer.services.triage import rescore_slate as rescore
    return await asyncio.to_thread(rescore.rescore_slate)


# ---------------------------------------------------------------------------
# Today batch keep/trash (Stage 1 of the two-stage reading flow)
# ---------------------------------------------------------------------------
# Per-card decision + reason chips live in ``_daily_verdict`` (POST
# /api/daily/verdict, /api/daily/verdict/undo), mounted above.


class BatchItemsRequest(BaseModel):
    item_ids: list[Annotated[int, Field(strict=True, gt=0, lt=2**63)]] = Field(
        ..., min_length=1,
        description="processed_feed_items PKs (SlatePaper.item_id) to act on.",
    )
    target_collection_key: str | None = Field(
        default=None,
        description="Zotero collection key to file into (from the picker); None → Inbox.",
    )


async def add_to_library(body: BatchItemsRequest) -> dict[str, Any]:
    """Materialize the selected Today cards into a chosen Zotero collection (default
    Inbox) + record a positive training label. Acted cards drop out of the slate on
    next fetch."""
    return await asyncio.to_thread(
        daily_actions.add_to_library, body.item_ids, body.target_collection_key,
    )


async def trash_papers(body: BatchItemsRequest) -> dict[str, Any]:
    """Record dont_read (strong negative) for the selected cards + mark them
    read. Acted cards drop out of the slate on next fetch."""
    return await asyncio.to_thread(daily_actions.trash, body.item_ids)


@router.get("/api/daily/gate-audit")
async def get_gate_audit() -> dict[str, Any]:
    return await asyncio.to_thread(gate_audit.today_draw, _db_path(), datetime.now(timezone.utc))


@router.get("/api/daily/gate-audit/summary")
async def get_gate_audit_summary() -> dict[str, Any]:
    return await asyncio.to_thread(gate_audit.summary, _db_path())


router.add_api_route("/api/daily", get_daily, methods=["GET"])
router.add_api_route("/api/daily/evidence", get_daily_evidence, methods=["GET"])
router.add_api_route("/api/daily/evidence/run", run_daily_evidence, methods=["POST"])
router.add_api_route(
    "/api/daily/role-verdict", submit_role_verdict_body, methods=["POST"],
)
router.add_api_route(
    "/api/daily/triage-backlog", trigger_triage_backlog, methods=["POST"],
)
router.add_api_route(
    "/api/daily/triage-status", get_triage_status, methods=["GET"],
)
router.add_api_route(
    "/api/daily/retry-preparation", retry_preparation, methods=["POST"],
)
router.add_api_route(
    "/api/daily/rescore-slate", rescore_slate, methods=["POST"],
)
router.add_api_route(
    "/api/daily/add-to-library", add_to_library, methods=["POST"],
)
router.add_api_route(
    "/api/daily/trash", trash_papers, methods=["POST"],
)
router.add_api_route(
    "/api/daily/{item_key}/role-verdict", submit_role_verdict, methods=["POST"],
)
