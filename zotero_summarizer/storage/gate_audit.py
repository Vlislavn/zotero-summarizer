"""Frozen daily gate-audit frames and atomic, label-only verdicts."""
from __future__ import annotations

import json
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from random import Random

from zotero_summarizer.storage._repo_labels import upsert_label_verdict
from zotero_summarizer.storage.db_core import _connect_to
from zotero_summarizer.storage.feeds_constants import (
    DECISION_AWAITING_REVIEW, DECISION_BLACK_SWAN, DECISION_GATE_REJECTED,
    DECISION_REJECTED_DAILY_CUTOFF, DECISION_REJECTED_ELBOW, DECISION_SELECTED,
    DECISION_TRIAGED_PENDING,
)
from zotero_summarizer.storage.feeds_history import current_feed_verdict
from zotero_summarizer.storage.feeds_lookup import materialized_key_for

# (inclusive lower bound, exclusive upper bound, daily quota)
BANDS = ((1.8, 2.0, 5), (1.5, 1.8, 3), (1.0, 1.5, 2))
_KEPT = (DECISION_AWAITING_REVIEW, DECISION_TRIAGED_PENDING, DECISION_SELECTED,
         DECISION_BLACK_SWAN, DECISION_REJECTED_DAILY_CUTOFF, DECISION_REJECTED_ELBOW)
_KEPT_PARAMS = ",".join("?" for _ in _KEPT)


def _rows_for_frame(conn, cutoff, first_cutoff, after_id):
    # First occurrence by stable identity, independent of later decision edits.
    # Never audit a reject that also appears in the kept pool.
    return conn.execute(f"""
        SELECT p.* FROM processed_feed_items p
        WHERE p.id > ? AND p.created_at >= ? AND p.stable_feed_key <> ''
          AND p.decision IN (?,{_KEPT_PARAMS})
          AND NOT EXISTS (
              SELECT 1 FROM processed_feed_items prior
              WHERE prior.stable_feed_key = p.stable_feed_key AND prior.id < p.id
                AND prior.created_at >= ?
          )
          AND (p.decision <> ? OR NOT EXISTS (
              SELECT 1 FROM processed_feed_items sibling
              WHERE sibling.stable_feed_key = p.stable_feed_key AND sibling.decision IN ({_KEPT_PARAMS})
          ))
        ORDER BY p.id
    """, (after_id, cutoff, DECISION_GATE_REJECTED, *_KEPT, first_cutoff, DECISION_GATE_REJECTED, *_KEPT))


def _snapshot(conn, rows, day: str) -> dict:
    rng = Random(f"gate-audit:{day}")
    pools: list[list[int]] = [[] for _ in BANDS]
    kept, outside, labelled = [], 0, 0
    for raw in rows:
        row = dict(raw)
        if row["decision"] != DECISION_GATE_REJECTED:
            kept.append(row["id"])
            continue
        score = row["composite_score"]
        band = next((i for i, (lo, hi, _) in enumerate(BANDS) if score is not None and lo <= score < hi), None)
        if band is None:
            outside += 1
        elif current_feed_verdict(conn, row) or materialized_key_for(conn, row):
            labelled += 1
        else:
            pools[band].append(row["id"])
    bands = []
    for pool, (_, _, quota) in zip(pools, BANDS, strict=True):
        ids = rng.sample(pool, min(quota, len(pool)))
        bands.append({"size": len(pool), "inclusion_probability": len(ids) / len(pool) if pool else None,
                      "draws": [{"item_id": pk, "priority": None} for pk in ids]})
    return {"kept": kept, "outside_bands": outside, "already_labelled": labelled, "bands": bands}


def _day_snapshot(conn, day: str) -> dict | None:
    row = conn.execute("SELECT snapshot_json FROM gate_audit_days WHERE day = ?", (day,)).fetchone()
    return json.loads(row[0]) if row else None


def _ensure_snapshot(conn, now: datetime) -> dict:
    day = now.astimezone().date().isoformat()
    cutoff = (now.astimezone(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        saved = _day_snapshot(conn, day)
        if saved is not None:
            return saved
        first_cutoff, after_id = conn.execute(
            "SELECT MIN(cutoff), COALESCE(MAX(through_id), 0) FROM gate_audit_days"
        ).fetchone()
        through_id, = conn.execute("SELECT COALESCE(MAX(id), 0) FROM processed_feed_items").fetchone()
        saved = _snapshot(conn, _rows_for_frame(conn, cutoff, first_cutoff or cutoff, after_id), day)
        conn.execute("INSERT INTO gate_audit_days VALUES (?, ?, ?, ?)", (day, cutoff, through_id, json.dumps(saved)))
    return saved


def _draws(snapshot):
    return (draw for band in snapshot["bands"] for draw in band["draws"])


def today_draw(db_path: Path, now: datetime) -> list[dict]:
    with closing(_connect_to(db_path)) as conn:
        day = now.astimezone().date().isoformat()
        saved = _day_snapshot(conn, day) or _ensure_snapshot(conn, now)
        picks = sorted(_draws(saved), key=lambda draw: draw["item_id"])
        # Do not let position disclose the band.
        Random(f"gate-audit:display:{day}").shuffle(picks)
        papers = []
        for draw in picks:
            row = conn.execute("SELECT * FROM processed_feed_items WHERE id = ?", (draw["item_id"],)).fetchone()
            if row is not None:
                papers.append({**dict(row), "user_priority": draw["priority"]})
    return papers


def save_verdict(db_path: Path, day: str, item_id: int, priority: str, *, comment: str,
                 reasons_json: str | None) -> tuple | None:
    """Record the first blind rating and its user label together; never update feed rows."""
    with closing(_connect_to(db_path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        saved = _day_snapshot(conn, day)
        draw = next((row for row in _draws(saved) if row["item_id"] == item_id), None) if saved else None
        if not draw:
            return None
        if draw["priority"] is not None:
            return ((draw["label_id"], draw["item_key"], None, False, draw["reasons_saved"])
                    if draw["priority"] == priority else None)
        row = conn.execute(f"""SELECT * FROM processed_feed_items p
            WHERE id = ? AND decision = ? AND NOT EXISTS (
                SELECT 1 FROM processed_feed_items sibling WHERE sibling.stable_feed_key = p.stable_feed_key
                  AND sibling.decision IN ({_KEPT_PARAMS})
            )""", (item_id, DECISION_GATE_REJECTED, *_KEPT)).fetchone()
        if row is None or current_feed_verdict(conn, dict(row)) or materialized_key_for(conn, dict(row)):
            return None
        key = row["stable_feed_key"]
        label_id, _ = upsert_label_verdict(conn, item_key=key, user_priority=priority,
                                          original_derived_priority=row["reading_priority"] or "unknown",
                                          comment=comment, reasons_json=reasons_json)
        draw.update(priority=priority, label_id=label_id, item_key=key, reasons_saved=reasons_json is not None)
        conn.execute("UPDATE gate_audit_days SET snapshot_json = ? WHERE day = ?", (json.dumps(saved), day))
    return label_id, key, row["reading_priority"], True, reasons_json is not None


def _kept_priority(conn, item_id):
    row = conn.execute("SELECT * FROM processed_feed_items WHERE id = ?", (item_id,)).fetchone()
    if row is None:
        return None
    verdict = current_feed_verdict(conn, dict(row))
    if verdict and verdict["source"] == "user":
        return verdict["user_priority"]
    key = materialized_key_for(conn, dict(row))
    if key:
        verdict = conn.execute("SELECT user_priority FROM label_verdicts WHERE item_key = ? AND source = 'user'",
                               (key,)).fetchone()
        return verdict[0] if verdict else None
    return None


def history(db_path: Path) -> tuple[list[dict], list[str | None]]:
    with closing(_connect_to(db_path)) as conn, conn:
        conn.execute("BEGIN")
        days = [json.loads(row[0]) for row in conn.execute("SELECT snapshot_json FROM gate_audit_days ORDER BY day")]
        kept = [_kept_priority(conn, pk) for day in days for pk in day["kept"]]
    return days, kept
