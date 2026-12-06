"""Re-score the current Today slate IN PLACE with the loaded classifier gate.

After a gate upgrade (e.g. the prestige-signal change), already-triaged
slate rows keep the scores they were given at triage time — the triage state
machine treats decisions as terminal and never re-scores them. This module
re-runs the *current* in-memory gate over the slate's candidate pool (the
``awaiting_review`` + ``triaged_pending`` rows the Today tab shows) and rewrites
ONLY their gate-derived fields (``composite_score`` / ``reading_priority`` /
``shap_contribs_json``) via :func:`storage.feeds.update_scores`.

Guarantees:
  * **No decision / read-status change** — handled items stay handled and are
    never re-surfaced (we even skip rows the user already acted on).
  * **Live gate** — uses ``get_state().classifier_gate``, so restart the server
    first if you just trained a new artifact with an unchanged golden-CSV sha
    (the daemon's auto-swap only fires on a sha drift).
  * Faithful to the gate-only drain: ``composite_score = calibrated_score·5``,
    ``reading_priority = predicted_priority`` — the same mapping ``_gate`` writes.

Limitation: the feed item's original venue string isn't persisted, so the minor
``has_venue`` feature is reconstructed from the stored OpenAlex venue when
available; the prestige feature (the thing that changed) reconstructs exactly
from the cached OpenAlex ``citation_percentile``.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any

from zotero_summarizer.services._common import settings as get_settings
from zotero_summarizer.services._common import state as get_state
from zotero_summarizer.services.triage.daily_select import _fetch_primary_unhandled
from zotero_summarizer.services.triage.daily_select._candidate import row_prestige
from zotero_summarizer.storage import feeds as feeds_storage

LOGGER = logging.getLogger(__name__)
_LOOKBACK_HOURS = 168
_BACKLOG_CAP = 25
_RESCORE_RECEIPT_LOCK = Lock()
_last_default_rescore: tuple[Path, str] | None = None


def _venue_from_payload(payload: dict[str, Any]) -> str:
    summary = payload.get("summary") if isinstance(payload, dict) else None
    if not isinstance(summary, dict):
        return ""
    return str(summary.get("prestige_venue") or summary.get("venue") or "")


def _item_from_row(row: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    """Reconstruct the gate-input item dict from a stored row (see module
    limitation re: venue)."""
    guid = (row.get("guid") or "").strip()
    return {
        "item_key": str(row.get("feed_item_id") or guid or f"row-{row['id']}"),
        "item_id": row.get("feed_item_id"),
        "title": row.get("title") or "",
        "abstract": row.get("abstract") or "",
        "doi": (row.get("doi") or "").strip(),
        # gate reads (publication_date or year)[:4]; pub_year is the stored year.
        "year": str(row.get("pub_year") or ""),
        "venue": _venue_from_payload(payload),
    }


def _repack_payload(old_payload: dict[str, Any], pred: Any) -> str:
    """Rebuild ``shap_contribs_json``: refresh the gate's SHAP + aux_context
    (now carrying ``citation_percentile``) while PRESERVING the LLM summary
    (authors/venue/rationale) and any audit marker the row already had."""
    summary = old_payload.get("summary") if isinstance(old_payload, dict) else None
    payload: dict[str, Any] = {
        "shap": pred.shap_contribs,
        "aux_context": pred.aux_context,
        "summary": summary,
    }
    if isinstance(old_payload, dict) and old_payload.get("audit_pick"):
        payload["audit_pick"] = True
    return json.dumps(payload)


def _priority_hist(rows: list[dict[str, Any]]) -> dict[str, int]:
    hist: dict[str, int] = {}
    for r in rows:
        hist[r.get("reading_priority") or "?"] = hist.get(r.get("reading_priority") or "?", 0) + 1
    return hist


def rescore_slate(
    *, lookback_hours: int = _LOOKBACK_HOURS, backlog_cap: int = _BACKLOG_CAP,
    skip_if_current: bool = False,
) -> dict[str, Any]:
    """Re-score the current Today pool in place. Only a drain with no new rows
    opts out when this project last completed a default rescore under this gate."""
    global _last_default_rescore
    gate = getattr(get_state(), "classifier_gate", None)
    if gate is None:
        return {"rescored": 0, "message": "Classifier gate not loaded — restart the server first."}

    settings_ = get_settings()
    gate_sha = gate.model_sha256
    default_pool = (lookback_hours, backlog_cap) == (_LOOKBACK_HOURS, _BACKLOG_CAP)
    receipt = (settings_.triage_db_path, gate_sha)
    with _RESCORE_RECEIPT_LOCK:
        if skip_if_current and default_pool and receipt == _last_default_rescore:
            LOGGER.info("rescore_slate: skipped unchanged gate=%s with no new backlog rows", gate_sha[:12])
            return {"rescored": 0, "message": "Slate already scored by the current gate."}
        # If this attempt fails, an older success cannot cover its new rows.
        _last_default_rescore = None
    config = get_state().app_state.config
    now = datetime.now(timezone.utc)
    started = time.monotonic()
    LOGGER.info("rescore_slate: starting gate=%s", gate_sha[:12])

    conn = sqlite3.connect(str(settings_.triage_db_path))
    conn.row_factory = sqlite3.Row
    try:
        rows, _fellback = _fetch_primary_unhandled(
            conn, lookback_hours=lookback_hours, backlog_cap=backlog_cap, now=now,
        )
        scorable = [r for r in rows if (r.get("abstract") or "").strip()]
        if not scorable:
            with _RESCORE_RECEIPT_LOCK:
                _last_default_rescore = receipt if default_pool else None
            return {"rescored": 0, "message": "No scorable slate rows in window.", "candidates": len(rows)}

        payloads = {r["id"]: (json.loads(r["shap_contribs_json"]) if (r.get("shap_contribs_json") or "").strip() else {})
                    for r in scorable}
        items = [_item_from_row(r, payloads[r["id"]]) for r in scorable]
        preds = gate.predict(
            items, corpus_db_path=settings_.corpus_db_path,
            goals_config=config, return_shap=True,
        )
        by_key = {p.item_key: p for p in preds}

        before_priority = _priority_hist(scorable)
        before_prestige = [row_prestige(r, payloads[r["id"]]) for r in scorable]

        rescored = 0
        skipped = 0
        after_rows: list[dict[str, Any]] = []
        for row, item in zip(scorable, items):
            pred = by_key.get(item["item_key"])
            if pred is None:  # featurisation skipped (no title/abstract) — leave as-is
                skipped += 1
                continue
            composite = float(pred.calibrated_score) * 5.0
            new_json = _repack_payload(payloads[row["id"]], pred)
            feeds_storage.update_scores(
                conn, row_id=int(row["id"]),
                composite_score=composite,
                reading_priority=pred.predicted_priority,
                shap_contribs_json=new_json,
            )
            rescored += 1
            after_rows.append({
                "reading_priority": pred.predicted_priority,
                "_payload": json.loads(new_json),
            })
        with _RESCORE_RECEIPT_LOCK:
            conn.commit()
            _last_default_rescore = receipt if default_pool else None
    finally:
        conn.close()

    after_prestige = [row_prestige({}, ar["_payload"]) for ar in after_rows]
    LOGGER.info("rescore_slate: rescored=%d skipped=%d gate=%s elapsed_seconds=%.2f",
                rescored, skipped, gate_sha[:12], time.monotonic() - started)
    return {
        "rescored": rescored,
        "skipped": skipped,
        "candidates": len(rows),
        "gate_sha": gate_sha,
        "before": {
            "by_priority": before_priority,
            "prestige_known": sum(1 for p in before_prestige if p > 0),
        },
        "after": {
            "by_priority": _priority_hist(after_rows),
            "prestige_known": sum(1 for p in after_prestige if p > 0),
        },
    }
