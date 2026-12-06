"""Opt-in, serial Today evidence pass. Reads do not rank, fetch or start work."""
from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime
from decimal import Decimal
from functools import partial
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from zotero_summarizer import model_journal
from zotero_summarizer.integrations import jev
from zotero_summarizer.integrations.llm import to_text
from zotero_summarizer.models.config import EvidencePassConfig, GoalsConfig
from zotero_summarizer.models.providers import ProviderType, ResolvedStage, resolve_stage
from zotero_summarizer.runtime import request_memo
from zotero_summarizer.services._common import LOGGER, settings, state
from zotero_summarizer.services.card import evidence
from zotero_summarizer.services.library import _jev_checklist, _paper_read_pdf, _pdf_acquire
from zotero_summarizer.services.library._flight import FlightLatch, run_in_background
from zotero_summarizer.services.library.app_library_reader import AppLibraryReader
from zotero_summarizer.services.llm import factory, jev_engine
from zotero_summarizer.services.llm.json_response import extract_json_blob
from zotero_summarizer.services.triage import daily_select
from zotero_summarizer.settings import offline_requested
from zotero_summarizer.storage import today_evidence as repo

_LATCH = FlightLatch()
# One bounded full-text ask and one much smaller source-segment confirmation: $0.0024 total.
_ASK_MICROUSD = 1800
_CONFIRM_MICROUSD = 600
_MAX_CLOUD_BYTES = 74_000  # T32 excerpt size: longer texts drew HTTP 400 from Jev (measured in T74)
_SHIM_URL = "http://127.0.0.1:43112/v1"
_PUBLIC_ROUTES = {"arxiv", "biorxiv", "pmc", "openalex", "unpaywall", "direct"}
_CONTRACT = "today-evidence-v1"
_PDF_FAILURE = {
    "needs_login": "library login required",
    "offline_uncached": "PDF not cached while offline",
    "browser_not_attempted": "no PDF found without browser access",
    "browser_extra_unavailable": "browser access unavailable",
}


def _config() -> EvidencePassConfig:
    holder = state().app_state
    return (getattr(holder.config, "evidence_pass", None) if holder else None) or EvidencePassConfig()


def status(db_path: Path, keys: list[str]) -> dict:
    cached, summary = repo.snapshot(db_path, keys, enabled=_config().enabled)
    unknown = evidence.empty_facts()
    missing = dict(state="none", reason=None, facts=unknown, coverage="none", checked_at=None)
    for row in cached.values():
        row["facts"] = evidence.with_questions(row["facts"]) if row["facts"] is not None else unknown
    return {"evidence": {key: cached.get(key, missing) for key in keys}, "evidence_run": summary}


def start(db_path: Path) -> bool:
    if not _config().enabled or not _LATCH.try_start():
        return False
    try:
        run_in_background(lambda: _run(db_path), name="today-evidence")
    except RuntimeError:
        _LATCH.finish()
        raise
    return True


def _revisions(db_path: Path) -> dict[str, str]:
    from zotero_summarizer.services.library import deep_review

    with request_memo():
        deep_review.usable_reviews(readonly=True)
        slate = daily_select.assemble_daily_slate(db_path=db_path, policy="analyzed")
    return {paper.stable_feed_key: sha256(repr((_CONTRACT, paper.item_id, paper.title, paper.url)).encode()).hexdigest()
            for paper in (*slate.papers, *slate.overflow, *slate.unreviewed) if paper.stable_feed_key}


def _run(db_path: Path) -> None:
    try:
        with repo.worker_lock(db_path) as owns_worker:
            if owns_worker and _config().enabled:
                _process(db_path)
    except Exception as exc:  # background boundary, never log exception text or payload
        LOGGER.error("Today evidence worker failed (%s)", type(exc).__name__)
    finally:
        _LATCH.finish()


def _process(db_path: Path) -> None:
    config = _config()
    run, keys = repo.enqueue(db_path, _revisions(db_path), cloud=config.allow_cloud)
    reader = AppLibraryReader(db_path)
    for key in keys:
        config = _config()
        if not config.enabled:
            repo.stop(db_path, run, "evidence disabled")
            return
        work = repo.Claim(key, run, datetime.now().date().isoformat())
        paused = repo.claim(db_path, work, max_run=config.max_per_run, max_day=config.max_per_day)
        paused = paused or _check_paper(db_path, work, reader, config.per_paper_deadline_secs)
        if paused:
            repo.stop(db_path, run, paused)
            return
    repo.stop(db_path, run, None if _config().allow_cloud else "cloud not allowed")


def _check_paper(db_path: Path, work: repo.Claim, reader: AppLibraryReader, seconds: float) -> str | None:
    deadline = monotonic() + seconds
    facts, coverage = evidence.empty_facts(), "none"
    reason = None
    paused = None
    try:
        detail = reader.get_item_detail(work.key)
        if detail is None:
            reason = "paper no longer in feed"
        else:
            fresh = _config().allow_cloud and not offline_requested()
            cache = TemporaryDirectory(prefix="evidence-pdf-", dir=db_path.parent) if fresh else nullcontext(None)
            with cache as staging:
                acquired = _acquire(work.key, detail, deadline, Path(staging) if staging else None)
                if acquired.path is None or acquired.web_article:
                    reason = _PDF_FAILURE.get(acquired.outcome, "no PDF found")
                else:
                    facts = evidence.empty_facts(has_pdf=True)
                    facts, coverage, reason, paused = _check_pdf(db_path, work, detail, acquired, deadline)
    except TimeoutError:
        reason = "paper deadline reached"
    except Exception as exc:  # one malformed paper must not kill this run
        LOGGER.warning("Today evidence paper check failed (%s)", type(exc).__name__)
        reason = "could not check paper evidence"
    status = "unavailable" if reason else "queued" if paused else "done"
    repo.save(db_path, work.key, state=status, reason=reason, facts=facts, coverage=coverage)
    return paused


def _acquire(key: str, detail: dict, deadline: float, fresh: Path | None) -> _pdf_acquire.AcquireResult:
    config = state().app_state.config
    acquired = _pdf_acquire.acquire_pdf_for(
        key, detail, allow_headed_fallback=False, allow_browser=bool(config.university_access.headless),
        deadline=deadline, fresh_cache=fresh,
    )
    _pdf_acquire.remaining(deadline, 1)
    return acquired


def _check_pdf(db_path: Path, work: repo.Claim, detail: dict, acquired: _pdf_acquire.AcquireResult,
               deadline: float) -> tuple[dict, str, str | None, str | None]:
    stub = evidence.empty_facts(has_pdf=True)
    repo.save(db_path, work.key, state="running", reason="checking_evidence", facts=stub, coverage="none")
    pdf = _paper_read_pdf.extract_pdf_content(acquired.path, use_docling=False, with_pages=True)
    body = pdf.get("full_text") or ""
    started = monotonic()
    facts = evidence.project_rules(pdf)
    paper = model_journal.Paper.from_text(settings(), work.key, body)
    if paper is not None:
        evidence.record_rules(paper, facts, seconds=monotonic() - started, empty=not body.strip())
    if not body.strip():
        return facts, "none", "no extractable PDF text", None
    coverage = _text_coverage(pdf)
    repo.save(db_path, work.key, state="running", reason="checking_evidence", facts=facts, coverage=coverage)
    if monotonic() >= deadline:
        return facts, coverage, "paper deadline reached", None
    allow_cloud = _config().allow_cloud
    public = (acquired.anonymous_fetch and acquired.source in _PUBLIC_ROUTES) or _config().allow_non_public_sources
    # Use the RSS paper title, never the PDF extractor's cache-filename fallback title.
    facts, cloud_coverage, reason, paused = _check_jev(
        db_path, work, deadline, facts, pdf, str(detail.get("title") or "")[:500], paper=paper,
        use_jev=allow_cloud and public,
    )
    if allow_cloud and not public and reason is None:
        reason = "cloud source not verified public"
    return facts, cloud_coverage or coverage, reason, paused


def _text_coverage(pdf: dict) -> str:
    return "full_text" if pdf.get("pages") and all(page.strip() for page in pdf["pages"]) else "partial_text"


def evidence_context(body: str) -> str:
    return body.encode()[:_MAX_CLOUD_BYTES].decode(errors="ignore")


def fallback_stage(config: GoalsConfig) -> ResolvedStage | None:
    """Never route Today evidence to a hosted/paid provider or alternate endpoint."""
    if not config.llm_enabled:
        return None
    stage = resolve_stage(config.llm_routing, "feed")
    provider = stage.provider
    if (provider.name == "pi-shim" and provider.type == ProviderType.openai and provider.auth_mode == "none"
            and (provider.base_url or "").rstrip("/") == _SHIM_URL):
        return stage.model_copy(deep=True)
    return None


def request_fallback(stage: ResolvedStage, prompt: str, *, deadline: float) -> dict | None:
    """One lean request, with no automatic retries or off-loopback transport."""
    client = None
    try:
        client = factory.build_client_for_provider(
            stage.provider, stage.model, enable_thinking=False, local_only=True, no_transport_retries=True,
            request_timeout_seconds=_pdf_acquire.remaining(deadline, float("inf")),
        )
        if monotonic() < deadline:
            raw = client.prompt(prompt)
            if monotonic() < deadline:
                return extract_json_blob(to_text(raw))
    except Exception as exc:  # evidence is best-effort; do not log paper text or provider bodies
        LOGGER.info("Today evidence fallback unavailable (%s)", type(exc).__name__)
    finally:
        if client is not None:
            client.close()
    return None


def _check_jev(db_path: Path, work: repo.Claim, deadline: float, facts: dict,
               pdf: dict, title: str, *, paper: model_journal.Paper | None = None,
               use_jev: bool = True) -> tuple[dict, str | None, str | None, str | None]:
    """Settle checklist facts without changing hosted Jev admission or spend."""
    keys = list(_jev_checklist.BANDS)
    started = monotonic()
    offline = offline_requested()
    target = jev_engine.target("cloud") if use_jev and not offline else None
    holder = state().app_state
    stage = fallback_stage(holder.config) if holder and not offline and _config().enabled else None
    fallback = partial(request_fallback, stage, deadline=deadline) if stage else None
    sent = 0
    cost = 0
    paused = None
    timed_out = False

    def request(target: jev.Target, payload: dict, questions: dict) -> dict | None:
        nonlocal sent, cost, paused, timed_out
        config = _config()
        if not config.enabled or not config.allow_cloud:
            paused = "cloud not allowed"
        elif datetime.now().date().isoformat() != work.day:
            paused = "daily budget date changed"
        elif monotonic() >= deadline:
            timed_out = True
        else:
            amount = _ASK_MICROUSD if sent == 0 else _CONFIRM_MICROUSD
            cap = int(Decimal(str(config.max_usd_per_day)) * 1_000_000)
            if repo.reserve(db_path, work, cap=cap, amount=amount):
                sent += 1
                if monotonic() < deadline:
                    cost += amount
                    return jev.ask(target, payload, questions, timeout=_pdf_acquire.remaining(deadline, 60))
                timed_out = True
            else:
                paused = "daily spend limit reached"
        return None

    body = pdf["full_text"]
    context = evidence_context(body)
    settled = _jev_checklist.settle(target, keys, context, title, request=request, preserve_text=True, fallback=fallback)
    audit = settled[3]
    fallback_audit = audit.get("fallback")
    if fallback_audit is not None:
        fallback_audit.update(provider=stage.provider.name, model=stage.model)
    timed_out = timed_out or monotonic() >= deadline
    _jev_checklist.record_journal(paper, keys, settled, seconds=monotonic() - started,
                                  usd_estimate=cost / 1_000_000, body=context, preserve_text=True,
                                  reason=paused or ("paper_deadline_reached" if timed_out else None))
    result = evidence.with_confirmed(facts, pdf, settled)
    coverage = "partial_text" if (sent or fallback_audit) and context != body else None
    if sent and not audit.get("full_text_sent"):
        coverage = "partial_text"
    if paused:
        return result, coverage, paused if sent else None, paused
    if timed_out:
        return result, coverage, "paper deadline reached", None
    if use_jev and audit["status"] != "ok":
        return result, coverage, "Jev unavailable", "Jev unavailable"
    return result, coverage, None, None
