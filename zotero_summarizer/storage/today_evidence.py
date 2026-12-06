"""Today evidence queue and quota counters; no review, label or Zotero writes."""
from __future__ import annotations

import fcntl
import json
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from zotero_summarizer.storage.db_core import _connect_ro, _connect_to


def _lock_path(path: Path) -> Path:
    return path.resolve().with_suffix(path.suffix + ".evidence.lock")


@contextmanager
def worker_lock(path: Path) -> Iterator[bool]:
    """One API/daemon worker per DB. The OS releases this lock on process death."""
    with _lock_path(path).open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


def _running_workers(path: Path) -> int:
    try:
        with _lock_path(path).open("r") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except FileNotFoundError:
        return 0
    except BlockingIOError:
        return 1
    return 0


@contextmanager
def _write(path: Path) -> Iterator[sqlite3.Connection]:
    with closing(_connect_to(path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        yield conn


def _reusable(row: sqlite3.Row, cloud: bool, retry_before: str) -> bool:
    if row["cloud_attempted"]:
        return True  # Never automatically repeat a potentially billed submission.
    if row["state"] == "done":
        return not cloud
    return row["state"] == "unavailable" and row["checked_at"] > retry_before


def enqueue(path: Path, revisions: Mapping[str, str], *, cloud: bool) -> tuple[int, list[str]]:
    """Under the worker lock, repair orphaned claims and pin a fresh ordered run."""
    now = datetime.now(timezone.utc)
    retry_before = (now - timedelta(days=1)).isoformat()
    with _write(path) as conn:
        conn.execute("""
            UPDATE today_evidence SET state='unavailable', reason='interrupted after cloud reservation', checked_at=?
            WHERE state='running' AND cloud_attempted=1
        """, (now.isoformat(),))
        conn.execute("UPDATE today_evidence SET state='queued', reason=NULL WHERE state='running'")
        run = conn.execute("""
            INSERT INTO today_evidence_run(slot, run_id) VALUES (1, 1)
            ON CONFLICT(slot) DO UPDATE SET run_id=run_id+1, attempts=0, stopped_reason=NULL
            RETURNING run_id
        """).fetchone()[0]
        # Obsolete queued tails are not part of this run. Keep extracted rules if a tail is deferred again.
        rows = {r["feed_key"]: r for r in conn.execute("SELECT * FROM today_evidence")}
        keys = [key for key, revision in revisions.items() if not (
            (row := rows.get(key)) is not None and row["revision"] == revision
            and _reusable(row, cloud, retry_before)
        )]
        conn.executemany("""
            INSERT INTO today_evidence(feed_key, revision, run_id, state) VALUES (?, ?, ?, 'queued')
            ON CONFLICT(feed_key) DO UPDATE SET revision=excluded.revision, run_id=excluded.run_id,
                state='queued', reason=NULL, cloud_attempted=0,
                facts_json=CASE WHEN revision=excluded.revision THEN facts_json ELSE NULL END,
                coverage=CASE WHEN revision=excluded.revision THEN coverage ELSE 'none' END,
                checked_at=CASE WHEN revision=excluded.revision THEN checked_at ELSE NULL END
        """, [(key, revisions[key], run) for key in keys])
    return run, keys


@dataclass(frozen=True)
class Claim:
    key: str
    run: int
    day: str


def claim(path: Path, work: Claim, *, max_run: int, max_day: int) -> str | None:
    """Account for one paper (also failures and rules-only checks) before starting it."""
    with _write(path) as conn:
        attempts = conn.execute("SELECT attempts FROM today_evidence_run WHERE run_id=?", (work.run,)).fetchone()[0]
        if attempts >= max_run:
            return "per-run limit reached"
        conn.execute("INSERT OR IGNORE INTO today_evidence_usage(day) VALUES (?)", (work.day,))
        if not conn.execute("UPDATE today_evidence_usage SET papers=papers+1 WHERE day=? AND papers<?",
                            (work.day, max_day)).rowcount:
            return "daily limit reached"
        conn.execute("UPDATE today_evidence_run SET attempts=attempts+1 WHERE run_id=?", (work.run,))
        conn.execute("UPDATE today_evidence SET state='running', reason='fetching_full_text' WHERE feed_key=?",
                     (work.key,))
    return None


def reserve(path: Path, work: Claim, *, cap: int, amount: int) -> bool:
    """Charge a single Jev wire request before it leaves. No refunds or paper text in the ledger."""
    with _write(path) as conn:
        changed = conn.execute("""
            UPDATE today_evidence_usage SET reserved_microusd=reserved_microusd+?
            WHERE day=? AND reserved_microusd+?<=?
        """, (amount, work.day, amount, cap)).rowcount
        if changed:
            conn.execute("UPDATE today_evidence SET cloud_attempted=1 WHERE feed_key=?", (work.key,))
    return bool(changed)


def save(path: Path, key: str, *, state: str, reason: str | None, facts: dict, coverage: str) -> None:
    checked = datetime.now(timezone.utc).isoformat() if state in {"done", "unavailable"} else None
    with _write(path) as conn:
        conn.execute("""
            UPDATE today_evidence SET state=?, reason=?, facts_json=?, coverage=?, checked_at=? WHERE feed_key=?
        """, (state, reason, json.dumps(facts), coverage, checked, key))


def stop(path: Path, run: int, reason: str | None) -> None:
    with _write(path) as conn:
        conn.execute("UPDATE today_evidence_run SET stopped_reason=? WHERE run_id=?", (reason, run))


def _read_run(conn: sqlite3.Connection, summary: dict) -> int:
    row = conn.execute("SELECT run_id, stopped_reason FROM today_evidence_run").fetchone()
    if row is None:
        return 0
    run = row["run_id"]
    counts = dict(conn.execute("SELECT state, COUNT(*) FROM today_evidence WHERE run_id=? GROUP BY state", (run,)))
    summary.update(total=sum(counts.values()), stopped_reason=row["stopped_reason"])
    for tag in ("done", "unavailable"):
        summary[tag] = counts.get(tag, 0)
    return run


def _read_rows(conn: sqlite3.Connection, keys: list[str], run: int) -> Iterator[sqlite3.Row]:
    for start in range(0, len(keys), 500):
        batch = keys[start:start + 500]
        params = ",".join("?" for _ in batch)
        yield from conn.execute(f"""
            SELECT * FROM today_evidence WHERE feed_key IN ({params}) AND (state!='queued' OR run_id=?)
        """, (*batch, run))


def snapshot(path: Path, keys: list[str], *, enabled: bool) -> tuple[dict[str, Any], dict[str, Any]]:
    """One read-only snapshot. Missing DB/table is a cold cache, not a migration trigger."""
    summary = dict(enabled=enabled, total=0, done=0, unavailable=0, running=0, stopped_reason=None)
    if not path.is_file():
        return {}, summary
    with closing(_connect_ro(path)) as conn:
        conn.execute("BEGIN")
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='today_evidence'").fetchone():
            return {}, summary
        run = _read_run(conn, summary)
        rows = {row["feed_key"]: dict(state=row["state"], reason=row["reason"],
                                    facts=json.loads(row["facts_json"] or "null"), coverage=row["coverage"],
                                    checked_at=row["checked_at"]) for row in _read_rows(conn, keys, run)}
    summary["running"] = _running_workers(path)
    return rows, summary
