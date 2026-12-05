"""Failed review attempts in the Settings-selected triage store."""
from __future__ import annotations

import json
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from zotero_summarizer.storage.db_core import _connect_ro, _connect_to


def _recent(path: Path, since: float, columns: str) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    with closing(_connect_ro(path)) as conn:
        return [dict(row) for row in conn.execute(
            f"SELECT {columns} FROM review_failures WHERE last_failed_at > ? ORDER BY last_failed_at DESC",
            (since,),
        )]


def recent(path: Path, *, since: float) -> list[dict[str, Any]]:
    """Full failure rows for the report."""
    return _recent(path, since, "*")


def recent_for_cooldown(path: Path, *, since: float) -> list[dict[str, Any]]:
    """Only the fields needed to compare inputs and explain a cooldown."""
    return _recent(path, since, "item_key, input_identity, source_path, source_kind, failure_kind")


def escalation_sha256(path: Path, *, item_key: str, input_identity: str) -> str | None:
    if not path.is_file():
        return None
    with closing(_connect_ro(path)) as conn:
        row = conn.execute("""
            SELECT rejection_details FROM review_failures WHERE item_key = ? AND input_identity = ?
        """, (item_key, input_identity)).fetchone()
    details = json.loads(row["rejection_details"]) if row else None
    return details.get("escalation_sha256") if isinstance(details, dict) else None


@dataclass(frozen=True, slots=True)
class Failure:
    item_key: str
    input_identity: str
    source_path: str
    source_kind: str
    kind: str
    fields: list[str]
    failed_at: float
    rejected_claims: tuple[str, ...] = ()
    missing_literals: tuple[str, ...] = ()
    escalation_sha256: str | None = None


def record(path: Path, failure: Failure) -> None:
    if not path.is_file():
        return  # The application/CLI startup owns migrations and DB initialization.
    details = {
        "rejected_claims": [claim[:240] for claim in failure.rejected_claims[:12]],
        "missing_literals": failure.missing_literals if failure.kind == "numeric_preflight" else (),
    }
    if failure.escalation_sha256 is not None:
        details["escalation_sha256"] = failure.escalation_sha256
    with closing(_connect_to(path)) as conn, conn:
        conn.execute("""
            INSERT INTO review_failures
                (item_key, input_identity, source_path, source_kind, failure_kind, fields, last_failed_at,
                 rejection_details)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(item_key, input_identity) DO UPDATE SET
                source_path = excluded.source_path, source_kind = excluded.source_kind,
                failure_kind = excluded.failure_kind, fields = excluded.fields,
                rejection_details = excluded.rejection_details,
                attempts = review_failures.attempts + 1, last_failed_at = excluded.last_failed_at
        """, (failure.item_key, failure.input_identity, failure.source_path, failure.source_kind,
              failure.kind, json.dumps(failure.fields), failure.failed_at, json.dumps(details)))


def clear(path: Path, item_key: str) -> None:
    if path.is_file():
        with closing(_connect_to(path)) as conn, conn:
            conn.execute("DELETE FROM review_failures WHERE item_key = ?", (item_key,))
