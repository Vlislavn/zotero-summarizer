"""Local best-effort journal. Callers project decisions, never pass prompts or raw responses."""
from __future__ import annotations

import atexit
import hashlib
import json
import logging
import os
import queue
import re
import stat
import threading
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from zotero_summarizer.settings import Settings

_LOG = logging.getLogger(__name__)
_MAX_ROW = 64 * 1024
_DAY_FILE = re.compile(r"\d{4}-\d{2}-\d{2}\.jsonl")
_PAPER_KEY = re.compile(r"feed:[gdal]:[0-9a-f]{64}|[A-Z0-9]{8}")
_IDENTIFIER = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:/@ -]{0,119}")
_SENSITIVE = re.compile(
    r"[/\\]{2}|\bwww\.|\S+\.\w{2,}[/@?]|%2[fF]|%3[aA]|\b(?:bearer|cookies?|authorization)\b"
    r"|\b(?:x-api-key|api[ _-]?key|access[ _-]?token|password|secret|signature|token)['\"]?\s*[:=]"
    r"|\b(?:sk[-_]|gh[pousr]_|github_pat_|hf_|AKIA)[\w-]+|\b[A-Za-z0-9_=-]{32,}\b",
    re.IGNORECASE,
)
_PENDING: queue.Queue[tuple[Path, int, date, dict] | None] = queue.Queue(maxsize=256)
_LOCK = threading.Lock()
_WORKER: threading.Thread | None = None
_WARNED = False


def _warn_once(exc: Exception) -> None:
    global _WARNED
    with _LOCK:
        if _WARNED:
            return
        _WARNED = True
    _LOG.warning("Model journal dropped an event (%s)", type(exc).__name__)


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def contract_hash(*parts: Any) -> str:
    return sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False))


def safe_identifier(value: Any) -> str | None:
    if isinstance(value, str) and _IDENTIFIER.fullmatch(value) and not _SENSITIVE.search(value):
        return value
    return None


def safe_excerpt(value: Any, *, limit: int = 480) -> str | None:
    """Only for grounded quotes or named parameters. Omit sensitive spans before truncation."""
    if not isinstance(value, str) or not value.strip() or _SENSITIVE.search(value):
        return None
    return " ".join(value.split())[:limit]


@dataclass(frozen=True, slots=True)
class Paper:
    settings: Settings
    key: str
    content_sha256: str | None
    text_length: int | None

    @classmethod
    def from_text(cls, settings: Settings, key: str, text: str | None) -> Paper | None:
        if not settings.model_journal_enabled or not _PAPER_KEY.fullmatch(key):
            return None
        return cls(settings, key, sha256(text) if text is not None else None, len(text) if text is not None else None)

    def emit(self, stage: str, project: Callable[[], dict], *, evidence: dict | None = None) -> None:
        """Project a small allowlisted decision and enqueue it; no filesystem work on this path."""
        try:
            now = datetime.now(UTC)
            row = dict(
                schema_version=1, ts=now.isoformat(timespec="milliseconds"), stage=stage,
                paper_key=self.key, content_sha256=self.content_sha256, text_length=self.text_length,
                provider=None, model=None, model_version=None, prompt_schema_hash=None,
                tokens_in=None, tokens_out=None, tokens_cached=None, seconds=None,
                usd_estimate=None, finish_reason=None,
            )
            row.update(evidence or {})
            row.update(project())
            _ensure_worker()
            _PENDING.put_nowait((self.settings.model_journal_dir, self.settings.model_journal_retention_days,
                                 now.date(), row))
        except Exception as exc:  # noqa: BLE001 — diagnostics never determine review/evidence success
            _warn_once(exc)


def _ensure_worker() -> None:
    global _WORKER
    if _WORKER is not None:
        return
    with _LOCK:
        if _WORKER is None:
            worker = threading.Thread(target=_drain, daemon=True, name="model-journal")
            worker.start()
            _WORKER = worker


def _append(directory: Path, day: date, row: dict) -> None:
    record = (json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n").encode()
    if len(record) > _MAX_ROW:
        row = dict(row, decision={"status": "abstain", "reason": "journal_row_too_large"})
        record = (json.dumps(row, separators=(",", ":")) + "\n").encode()
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    if directory.is_symlink():
        raise OSError("Journal directory must not be a symlink")
    fd = os.open(directory / f"{day.isoformat()}.jsonl",
                 os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode) or os.write(fd, record) != len(record):
            raise OSError("Journal append failed")
    finally:
        os.close(fd)


def _prune(directory: Path, day: date, keep: int) -> None:
    cutoff = (day - timedelta(days=keep - 1)).isoformat() + ".jsonl"
    for path in directory.iterdir():
        if _DAY_FILE.fullmatch(path.name) and path.name < cutoff and path.is_file() and not path.is_symlink():
            path.unlink(missing_ok=True)


@atexit.register
def _flush_at_exit() -> None:
    if _WORKER is None:
        return
    try:
        _PENDING.put_nowait(None)
    except queue.Full as exc:
        _warn_once(exc)
    _WORKER.join(timeout=0.25)


def _drain() -> None:
    pruned: dict[Path, tuple[date, int]] = {}
    while True:
        pending = _PENDING.get()
        if pending is None:
            _PENDING.task_done()
            return
        directory, keep, day, row = pending
        try:
            _append(directory, day, row)
            if pruned.get(directory) != (day, keep):
                pruned[directory] = (day, keep)
                _prune(directory, day, keep)
        except Exception as exc:  # noqa: BLE001 — never block the producer on disk or report payloads
            _warn_once(exc)
        finally:
            _PENDING.task_done()
