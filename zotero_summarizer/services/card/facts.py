"""On-demand verified facts for a paper (Todo #36).

For a paper the collector gathers, by REUSING existing machinery, the facts the
owner decides on: full text (library acquisition chain), the paper's own live code
repo, what is published (prompts / evaluation protocol / judge-vs-human validation
with numbers / agent contracts / data), the reusable-method checklist, and who is
behind it (header affiliations + OpenAlex h-index). No new DB table, no migration,
no LLM, no UI — results are cached as JSON under a Settings data path, keyed by the
paper's STABLE identity (arXiv/DOI), with ``source_sha``, ``extractor_version`` and
per-fact ``fetched_at``/``ttl``.

Keying by arXiv/DOI identity is what makes facts alias-robust: a feed-key and the
Zotero-key for the same paper collapse to one entry. :func:`resolve_ref` fills a
bare key from the feed row through the existing ``feed_key`` alias resolver.

Compute on demand only — Today's top-K and on paper open. GitHub is probed through
the keyless HTML path (``integrations.github``) with liveness cached 7 d; artifacts
30 d; h-index 90 d. Everything fails soft.
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
from concurrent.futures import Future
from dataclasses import dataclass, replace
from pathlib import Path
from threading import Lock
from typing import Any, Callable

from zotero_summarizer.domain import normalize_doi
from zotero_summarizer.integrations._zotero_read_common import _arxiv_id_from_url_or_doi
from zotero_summarizer.services._common import LOGGER, settings
from zotero_summarizer.services._io import write_json_atomic
from zotero_summarizer.services.card._authors import author_facts
from zotero_summarizer.services.card._code import code_facts
from zotero_summarizer.services.card._fulltext import FullText, get_fulltext
from zotero_summarizer.services.card._literal_facts import collect_literal_facts
from zotero_summarizer.services.card._published import method_checklist, published_facts
from zotero_summarizer.services.card.evidence import _observe, _spans, empty_facts
from zotero_summarizer.services.library import _paper_body, source_text
from zotero_summarizer.services.library._flight import FlightLatch, run_in_background

EXTRACTOR_VERSION = "card-facts-4"
_refresh = FlightLatch()  # one migration job; do not queue a shelf of PDFs
_flights_lock = Lock()
_flights: dict[Path, Future[dict[str, Any]]] = {}
_SLOT_STATUS = {"found": "found", "not_found": "no_match", "unreadable": "unavailable"}

_DAY = 86400
TTL_LIVENESS = 7 * _DAY      # code repo reachability
TTL_ARTIFACTS = 30 * _DAY    # text source, published chips, method checklist
TTL_HINDEX = 90 * _DAY       # author h-index


@dataclass(frozen=True, slots=True)
class PaperRef:
    """What the collector needs to fetch + identify a paper. ``key`` is the caller's
    handle (feed/Zotero key); ``stable_key`` is the content identity used for caching."""

    key: str
    title: str = ""
    arxiv_id: str = ""
    doi: str = ""
    url: str = ""

    @property
    def stable_key(self) -> str:
        if self.arxiv_id:
            return f"arxiv:{self.arxiv_id}"
        norm = normalize_doi(self.doi)
        if norm:
            return f"doi:{norm}"
        return f"key:{self.key}"


def _cache_path(stable_key: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", stable_key)[:120]
    return settings().card_facts_dir / f"{safe}.json"


def _load(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data else None


def _fresh(data: dict[str, Any]) -> bool:
    if data.get("extractor_version") != EXTRACTOR_VERSION:
        return False
    code = data.get("code") or {}
    age = int(time.time()) - int(code.get("fetched_at") or 0)
    return age <= int(code.get("ttl") or TTL_LIVENESS)


def _retained(path: Path, embedded: dict | None) -> dict[str, Any] | None:
    cached = _load(path)
    if (embedded or {}).get("fulltext", {}).get("has_pdf") and not (cached or {}).get("fulltext", {}).get("has_pdf"):
        return embedded
    return cached or embedded


def _complete_flight(path: Path, flight: Future, collect: Callable[[], dict[str, Any]]) -> None:
    try:
        flight.set_result(collect())
    except BaseException as exc:
        flight.set_exception(exc)  # all joiners settle, even if the owner failed
    finally:
        with _flights_lock:
            del _flights[path]


def read_facts(ref: PaperRef, embedded: dict | None = None) -> dict[str, Any]:
    """Return retained facts now; refresh one stale card at a time without a queue."""
    path = _cache_path(ref.stable_key)
    with _flights_lock:
        cached = _retained(path, embedded)
        schedule = cached and not _fresh(cached) and path not in _flights and _refresh.try_start()
        if schedule:
            flight = _flights[path] = Future()
    if not cached:
        return collect_facts(ref)
    if schedule:
        def refresh():
            try:
                _complete_flight(path, flight, lambda: _collect(ref, path, cached))
                flight.result()
            finally:
                _refresh.finish()

        try:
            run_in_background(refresh, name="card-facts-refresh")
        except RuntimeError:
            _complete_flight(path, flight, lambda: cached)
            _refresh.finish()
    return cached


def _write(path: Path, facts: dict[str, Any]) -> None:
    try:
        write_json_atomic(path, facts, indent=1)
    except OSError as exc:
        LOGGER.info("card facts: cache write failed for %s: %s", path, exc)


def _card_text_facts(full: FullText, ref: PaperRef, body: str, reference_free: str, *,
                     offline: bool | None) -> dict[str, Any]:
    readable = bool(full.pages and body.strip() and not source_text.unreadable_source(body, ref.title))
    code = code_facts(replace(full, text=body) if readable else FullText(), ref.title, offline=offline)
    records = collect_literal_facts(full.text, body if readable else "", full.pages, code=code)
    slots = [dict(record, status=_SLOT_STATUS[record["status"]]) for record in records]
    if not readable:
        return {**empty_facts(has_pdf=False), "code": code, "slots": slots}

    published, method = published_facts(reference_free), method_checklist(body)
    spans = _spans({"pages": full.pages})
    for fact in (*published.values(), *method.values(), code):
        if quote := fact.get("evidence") or fact.get("url"):
            if observation := _observe(spans, quote, source="rule"):
                fact.update(observation)
    return {"fulltext": {"has_pdf": True}, "published": published, "method_checklist": method,
            "code": code, "slots": slots}


def collect_facts(
    ref: PaperRef, *, abstract: str = "", offline: bool | None = None, force: bool = False,
    embedded: dict | None = None,
) -> dict[str, Any]:
    """Re-read fresh facts or join the one in-flight collection for this key."""
    path = _cache_path(ref.stable_key)
    with _flights_lock:
        cached = _retained(path, embedded)
        if not force and cached and _fresh(cached):
            return cached
        flight = _flights.get(path)
        owner = flight is None
        if owner:
            flight = _flights[path] = Future()
    assert flight is not None
    if owner:
        _complete_flight(path, flight, lambda: _collect(ref, path, cached, abstract=abstract, offline=offline))
    return flight.result()


def _collect(ref: PaperRef, path: Path, prior: dict | None, *, abstract: str = "",
             offline: bool | None = None) -> dict[str, Any]:
    full = get_fulltext(ref, abstract=abstract)
    body, reference_free, _ = _paper_body.clean_views(full.text) if full.pages else ("", "", {})
    facts = _card_text_facts(full, ref, body, reference_free, offline=offline)
    if not facts["fulltext"]["has_pdf"] and prior:
        return prior
    author_text = full.text if facts["fulltext"]["has_pdf"] else abstract
    facts.update(
        stable_key=ref.stable_key, extractor_version=EXTRACTOR_VERSION, source_sha=full.source_sha,
        paper={"key": ref.key, "title": ref.title, "arxiv_id": ref.arxiv_id, "doi": ref.doi},
        authors=author_facts(author_text, doi=ref.doi, arxiv_id=ref.arxiv_id, title=ref.title),
    )
    facts["fulltext"].update(source=full.source, chars=full.chars)
    now = int(time.time())
    for group in ("fulltext", "published", "method_checklist", "code", "authors"):
        ttl = {"code": TTL_LIVENESS, "authors": TTL_HINDEX}.get(group, TTL_ARTIFACTS)
        facts[group].update(fetched_at=now, ttl=ttl)
    if facts["fulltext"]["has_pdf"]:
        _write(path, facts)  # an unavailable collection must not shadow embedded evidence
    return facts


def _feed_row(key: str) -> dict[str, Any] | None:
    """Resolve a feed/legacy key to its processed-feed row via the existing
    ``feed_key`` alias resolver. Fail-soft (no row / no DB → None)."""
    try:
        from zotero_summarizer.storage import feeds_lookup, repositories
        conn = sqlite3.connect(str(repositories.resolve_db_path()))
        conn.row_factory = sqlite3.Row
        try:
            row = feeds_lookup.get_processed_feed_item_by_stable_key(conn, key)
        finally:
            conn.close()
        return dict(row) if row else None
    except Exception as exc:  # noqa: BLE001 — resolution is best-effort
        LOGGER.info("card facts: feed-key resolution failed for %s: %s", key, exc)
        return None


def resolve_ref(
    key: str, *, title: str = "", url: str = "", doi: str = "", arxiv_id: str = "",
) -> PaperRef:
    """Build a :class:`PaperRef`, filling missing identity/fetch fields from the feed
    row (alias-resolved) and from a bare identity key. Explicit arguments always win."""
    k = str(key or "").strip()
    if not (title and (url or doi or arxiv_id)):
        row = _feed_row(k)
        if row:
            title = title or str(row.get("title") or "")
            doi = doi or str(row.get("doi") or "")
            arxiv_id = arxiv_id or str(row.get("arxiv_id") or "")
            url = url or str(row.get("guid") or "")
    # A bare identity key (``arxiv:<id>`` / ``doi:<id>``) carries the identity itself;
    # fill it so the acquisition chain has a fetchable target with no feed row.
    if not arxiv_id:
        arxiv_id = _arxiv_id_from_url_or_doi(k, "")
    if not doi and k.lower().startswith("doi:"):
        doi = k[4:].strip()
    if arxiv_id and not url:
        url = f"https://arxiv.org/abs/{arxiv_id}"
    return PaperRef(key=k, title=title, arxiv_id=arxiv_id, doi=doi, url=url)


__all__ = [
    "EXTRACTOR_VERSION", "PaperRef", "TTL_ARTIFACTS", "TTL_HINDEX", "TTL_LIVENESS",
    "collect_facts", "resolve_ref",
]
