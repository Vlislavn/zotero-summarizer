"""Cooldown for deterministic full-text review failures, not provider failures."""
from __future__ import annotations

import hashlib
import sqlite3
import time
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache, partial
from pathlib import Path

from zotero_summarizer.api.errors import APIError
from zotero_summarizer.model_journal import sha256
from zotero_summarizer.models import PaperDigest
from zotero_summarizer.models.providers import ProviderType, resolve_stage
from zotero_summarizer.services._common import LOGGER, settings, state
from zotero_summarizer.services.library import _digest_audit, _review_identity
from zotero_summarizer.services.library._digest_verification import DigestSourceRejected
from zotero_summarizer.services.library._field_repair import field_of
from zotero_summarizer.services.library._review_attempt import file_identity, journal_rule
from zotero_summarizer.storage import review_failures

_REASONS = {
    "numeric_preflight": "numbers not found in the paper",
    "verifier_support_not_established": "claims not supported by the paper",
}


@lru_cache(maxsize=1)
def _code_identity() -> str:
    """Logic edits invalidate failures without staling good review artifacts."""
    directory = Path(__file__).parent
    modules = ("deep_review", "quality_review", "_digest_verification", "_field_repair",
               "_paper_body", "_map_reduce", "_source_admission", "_digest_audit")
    return hashlib.sha256(b"\0".join((directory / f"{name}.py").read_bytes() for name in modules)).hexdigest()


def _input_hash(generation: str, source: str, kind: str) -> str:
    parts = (_code_identity(), generation, source, kind)
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()


@dataclass
class _FailureScope:
    item_key: str
    input_identity: str
    escalation_sha256: str | None = None


_FAILURE_SCOPE: ContextVar[_FailureScope | None] = ContextVar('review_failure_scope', default=None)


def escalation_memory(config, client, verification_source, response_format):
    """Return a repeat check only for tracked deterministic local review calls."""
    scope = _FAILURE_SCOPE.get()
    if scope is None:
        return None
    resolved = resolve_stage(config.llm_routing, 'deep_review')
    provider = resolved.provider
    temperature = (provider.extra_body or {}).get('temperature', provider.temperature)
    if (provider.type != ProviderType.openai or type(temperature) not in (float, int) or temperature != 0
            or getattr(client, 'journal_route', None) != (provider.name, resolved.model, True)):
        return None
    return partial(_repeated_escalation, scope, sha256(verification_source), response_format)


def _repeated_escalation(scope, source_sha, response_format, prompt, schema, digest) -> bool:
    fingerprint = _digest_audit.canonical_hash({
        'prompt_sha256': sha256(prompt), 'schema': schema.model_json_schema(), 'source_sha256': source_sha,
        'digest': digest.model_dump(mode='json'), 'response_format': response_format,
    })
    scope.escalation_sha256 = fingerprint
    try:
        previous = review_failures.escalation_sha256(settings().triage_db_path, item_key=scope.item_key,
                                                     input_identity=scope.input_identity)
    except (OSError, sqlite3.Error, ValueError) as error:
        LOGGER.warning('Could not read review escalation memory for %s: %s', scope.item_key, type(error).__name__)
        return False
    if previous != fingerprint:
        return False
    journal_rule('correction', lambda: {'status': 'skipped', 'reason': 'remembered_escalation_failure'})
    return True


@contextmanager
def remember_rejection(item_key: str, identity: dict[str, str], *, enabled: bool) -> Iterator[None]:
    scope = None
    if enabled and identity["source_sha256"] not in ("", "missing"):
        scope = _FailureScope(item_key, _input_hash(identity["generation_sha256"], identity["source_sha256"], identity["source_kind"]))
    token = _FAILURE_SCOPE.set(scope)
    try:
        yield
    except DigestSourceRejected as exc:
        if scope is not None and exc.failure_kind in _REASONS:
            fields = {field_of(claim) for claim in exc.rejected_claims}
            try:
                review_failures.record(settings().triage_db_path, review_failures.Failure(
                    item_key=item_key, input_identity=scope.input_identity, kind=exc.failure_kind,
                    fields=sorted(fields & PaperDigest.model_fields.keys()), source_path=identity["source_path"],
                    source_kind=identity["source_kind"], failed_at=time.time(),
                    rejected_claims=exc.rejected_claims, missing_literals=exc.missing_literals,
                    escalation_sha256=scope.escalation_sha256,
                ))
            except (OSError, sqlite3.Error) as store_error:
                LOGGER.warning("Could not remember review failure for %s: %s", item_key, store_error)
        raise
    finally:
        _FAILURE_SCOPE.reset(token)


def clear(item_key: str) -> None:
    try:
        review_failures.clear(settings().triage_db_path, item_key)
    except (OSError, sqlite3.Error) as exc:
        LOGGER.warning("Could not clear review failures for %s: %s", item_key, exc)


def active(keys: Collection[str] | None = None, *, db_path: Path | None = None,
           feed_only: bool = False) -> dict[str, str]:
    """Short reasons for default-focus failures under the current review inputs."""
    app = state()
    if app.app_state is None or (keys is not None and not keys):
        return {}
    config = app.app_state.config
    since = time.time() - config.quality_review.failure_retry_hours * 3600
    try:
        rows = review_failures.recent_for_cooldown(db_path or settings().triage_db_path, since=since)
    except (OSError, sqlite3.Error) as exc:
        LOGGER.warning("Could not read review failures: %s", exc)
        return {}
    relevant = [row for row in rows if (keys is None or row["item_key"] in keys)
                and (not feed_only or row["item_key"].startswith("feed:"))]
    if not relevant:
        return {}
    generation = _review_identity.build_review_identity(
        config=config, pdf_path="", source_kind="none", focus_prompt="")["generation_sha256"]
    library_keys = list({row["item_key"] for row in relevant if not row["item_key"].startswith("feed:")})
    try:
        paths = _review_identity._library_pdf_paths(app, library_keys) if library_keys else {}
    except (APIError, AttributeError, OSError, RuntimeError, ValueError) as exc:
        LOGGER.debug("Could not resolve review failure sources: %s", exc)
        paths = {}
    failures: dict[str, str] = {}
    for row in relevant:
        key = row["item_key"]
        attached = paths.get(key, "")
        if attached and row["source_kind"] == "override":
            continue  # The attachment now takes precedence over the acquired file.
        source = attached if row["source_kind"] == "library" else row["source_path"]
        reason = _REASONS.get(row["failure_kind"])
        if key not in failures and reason and source and _matches(source, generation, row):
            failures[key] = reason
    return failures


@lru_cache(maxsize=256)
def _held_source_sha(source: Path, _signature: tuple[int, ...]) -> str:
    # Status polling should not rehash an unchanged PDF each time.
    return file_identity(source)["sha256"]


def _matches(source: str, generation: str, row: dict) -> bool:
    try:
        path = Path(source)
        stat = path.stat()
        sha = _held_source_sha(path, (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns))
        return _input_hash(generation, sha, row["source_kind"]) == row["input_identity"]
    except OSError as exc:
        LOGGER.debug("Could not compare review failure source for %s: %s", row["item_key"], exc)
        return False
