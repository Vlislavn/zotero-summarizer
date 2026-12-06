"""Reference-free, author-blind full-text QUALITY evaluation.

Flags low-quality / highlights high-quality papers from the full text alone (no
citation counts), as a coarse 3-band verdict {flag/neutral/highlight} — never a
fine score (LLMs can't calibrate fine scales; ~3pt human-LLM error makes finer
granularity noise). Pipeline: cheap structural pre-filter + leakage red-flags →
decomposed yes/no/na rubric (3× self-consistency, bias-guarded) → RIGOURATE
overstatement check → conservative band aggregation with an asymmetric prestige
floor. ``quality_review.py`` (the digest LLM prompt) stays untouched; the rubric
logic lives here so each module keeps a single responsibility.
"""
from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import partial
from threading import Lock
from time import perf_counter, sleep
from typing import Any, TypeVar

from zotero_summarizer.integrations import jev
from zotero_summarizer.models import QualityEval
from zotero_summarizer.services.faithbench._corpus import PaperChunkIndex
from zotero_summarizer.services.library import _jev_checklist
from zotero_summarizer.services.library import _paper_type_checklists as pc
from zotero_summarizer.services.library import _quality_prompts as qp
from zotero_summarizer.services.library._concern_dedupe import dedupe_concerns
from zotero_summarizer.services.library._grounding import quote_is_grounded
from zotero_summarizer.services.library._prompt_security import paper_block
from zotero_summarizer.services.library._review_text import select_review_text
from zotero_summarizer.services.llm.probe_failure import is_transient_inference_failure

LOGGER = logging.getLogger(__name__)
_SINGLE_PASS_CONFIDENCE = 0.6
_T = TypeVar("_T")

# Structural signal patterns over the paper body (case-insensitive).
_PATTERNS: dict[str, re.Pattern[str]] = {
    "uncertainty": re.compile(r"\b(confidence interval|95%\s*ci|\bci\b|error bar|standard deviation|±|\bstd\b|p\s*[<=]|p-value|significan|multi-seed|across seeds)", re.I),
    "ablation": re.compile(r"\bablat", re.I),
    "external_validation": re.compile(r"\b(external validation|held[- ]out|independent (cohort|dataset|test)|out[- ]of[- ]distribution|external (cohort|test)|multi[- ]site|multi[- ]center)", re.I),
    "code_data_released": re.compile(r"(github\.com|gitlab\.com|zenodo\.org|huggingface\.co|osf\.io|figshare|/datasets?/|code (is )?(available|released)|publicly available)", re.I),
    "limitations": re.compile(r"\blimitation", re.I),
    "dataset_provenance": re.compile(r"\b(dataset|corpus|benchmark)\b.{0,80}\b(version|license|released|publicly|source|collected from|derived from)", re.I),
}
# Suspiciously perfect headline numbers without any leakage discussion. A bare near-1
# decimal (0.98 / 0.999) ALSO matches optimizer hyperparameters (Adam β2), dropout, and
# learning-rate schedules — so the value counts as a HEADLINE METRIC only when a
# performance-metric word sits next to it; without that gate, foundational methods papers
# (Transformer β2=0.98, BERT β2=0.999) were false-flagged on their optimizer settings.
_PERFECT_NUM = re.compile(r"\b(0\.9[89]\d*|1\.00|100(\.0)?%|99(\.\d+)?%)\b")
_METRIC_WORD = re.compile(
    r"\b(accuracy|accuracies|auroc|auprc|auc|f1|f-?score|dice|sensitivit|specificit|"
    r"precision|recall|iou|bleu|rouge|meteor|exact[- ]match|top-?\d|error[- ]rate|score|"
    r"achiev|reach|obtain|attain|outperform|state[- ]of[- ]the[- ]art|sota|correlation|"
    r"performance)\b", re.I)
_LEAKAGE_WORD = re.compile(r"\b(leakage|data leak|contaminat|patient[- ]level split|group(ed)?[- ]split)", re.I)


def _near_perfect_metric(text: str) -> bool:
    """A value near 1.0 / 100% reported AS a performance metric — i.e. a metric word
    within ~40 chars of it. Excludes bare near-1 decimals that are really hyperparameters
    (Adam β2, dropout, learning-rate schedules), the false positive that capped
    Transformer/BERT to ``flag`` despite A-grade coverage. ponytail: metric-word
    allowlist; broaden it if a genuine near-perfect metric is ever missed."""
    return any(_METRIC_WORD.search(text[max(0, m.start() - 40): m.end() + 40])
               for m in _PERFECT_NUM.finditer(text))
# Genuine patient/clinical context only. Bare bio/ML vocabulary (cell, protein, genom,
# cohort, bioinform) was matching technical ML papers ("cell-line embeddings", "training
# cohort") and mis-firing the clinical patient-split red flag. That flag now ALSO family-
# gates to CLIN at the caller; this narrower regex is the second, defence-in-depth guard.
# ponytail: keep tight — add a token back only if a real clinical paper is missed.
_CLINICAL = re.compile(r"\b(patient|clinical|diagnos|EHR|medical|disease|hospital)", re.I)
_AGENTIC = re.compile(r"\b(agent|autonom|multi[- ]agent|tool[- ]use|policy enforcement|orchestrat|llm[- ]agent)", re.I)


def _structural(sections: list[dict[str, Any]], full_text: str
                ) -> tuple[dict[str, bool], list[tuple[pc.Family, str]]]:
    """Cheap high-precision presence checks + leakage red-flags, each TAGGED with the
    criteria family it belongs to. The caller fires a flag only when that family is active
    for the paper's type — so the clinical patient-split flag (CLIN) never fires on a
    non-clinical empirical paper, and the leakage flag (EMP) never on a review. This
    function stays a pure flag GENERATOR (family-agnostic); the gating lives at the caller."""
    section_titles = " ".join(str(s.get("title") or "") for s in (sections or []))
    haystack = f"{section_titles}\n{full_text}"
    signals = {name: bool(rx.search(haystack)) for name, rx in _PATTERNS.items()}
    red_flags: list[tuple[pc.Family, str]] = []
    # Leakage (EMPIRICAL): a near-perfect headline METRIC (not an optimizer hyperparameter)
    # with no leakage discussion anywhere.
    if _near_perfect_metric(full_text) and not _LEAKAGE_WORD.search(full_text):
        red_flags.append((pc.Family.EMP,
                          "near-perfect headline metric with no leakage/contamination discussion"))
    # Clinical (CLIN): clinical data using plain cross-validation without a patient-level
    # split mention. Match patient/subject/group-level terminology ANYWHERE (papers write
    # "patient-level 5-fold cross-validation" — digits/words sit between the terms).
    if _CLINICAL.search(full_text) and re.search(r"\b(k[- ]?fold|cross[- ]validation)\b", full_text, re.I) \
            and not re.search(r"\b(patient|subject|group)[- ]level\b|grouped (k[- ]?fold|cv)", full_text, re.I):
        red_flags.append((pc.Family.CLIN,
                          "clinical data with cross-validation but no patient-level split stated"))
    return signals, red_flags


def _run_rubric(
    llm: Any, prompt: str, *, runs: int, reporter: Any = None, sub_concurrency: int = 1,
) -> list[qp.RubricLLMResponse]:
    """Self-consistency samples of the decomposed rubric (runs ≥ 1).

    When ``sub_concurrency > 1`` (remote provider) all samples are dispatched
    concurrently via a thread pool — the prompt is identical for every run so
    the aggregation/majority-vote result is unaffected. Sub-progress is reported
    via the thread-safe ``reporter.sub()`` as each future completes.
    When ``sub_concurrency == 1`` (local provider) the serial path is kept to
    protect host RAM.
    """
    total = max(1, runs)

    if sub_concurrency <= 1 or total <= 1:
        samples: list[qp.RubricLLMResponse] = []
        for i in range(total):
            samples.append(llm.pydantic_prompt(prompt=prompt, pydantic_model=qp.RubricLLMResponse))
            if reporter is not None:
                reporter.sub(i + 1, total)
        return samples

    # Parallel path: fan out all `total` calls, report monotonically as each lands.
    done_counter = 0
    counter_lock = Lock()
    ordered: list[qp.RubricLLMResponse | None] = [None] * total

    def _one(idx: int) -> tuple[int, qp.RubricLLMResponse]:
        return idx, llm.pydantic_prompt(prompt=prompt, pydantic_model=qp.RubricLLMResponse)

    with ThreadPoolExecutor(max_workers=min(sub_concurrency, total)) as pool:
        futures = {pool.submit(_one, i): i for i in range(total)}
        for future in as_completed(futures):
            idx, result = future.result()  # raises on LLM error → propagates
            ordered[idx] = result
            with counter_lock:
                done_counter += 1
                nonlocal_done = done_counter
            if reporter is not None:
                reporter.sub(nonlocal_done, total)

    return [s for s in ordered if s is not None]


def _majority(values: list[str], default: str = "na") -> str:
    vals = [v for v in values if v]
    return Counter(vals).most_common(1)[0][0] if vals else default


def _aggregate_rubric(samples: list[qp.RubricLLMResponse], items: list[pc.ChecklistItem], body: str, *, cut: bool
                      ) -> tuple[dict[str, str], dict[str, str], list[str], set[str]]:
    """Per-item majority verdict + grounded evidence; reject incomplete model output."""
    if not samples:
        raise ValueError("quality rubric returned no samples")
    for sample in samples:
        invalid = [item.key for item in items
                   if str(sample.checks.get(item.key, "")).strip().lower() not in {"yes", "no", "na"}]
        if invalid:
            raise ValueError("incomplete or invalid rubric criteria: " + ", ".join(invalid))
    rubric: dict[str, str] = {}
    evidence: dict[str, str] = {}
    grounded_yes: set[str] = set()
    for item in items:
        key = item.key
        verdicts = [str(s.checks.get(key, "")).strip().lower() for s in samples]
        verdict = _majority([v for v in verdicts if v in {"yes", "no", "na"}])
        rubric[key] = verdict
        # Prefer a GROUNDED quote from ANY sample that voted this verdict (don't
        # stop at the first sample — its quote may be ungrounded while a later
        # sample's is grounded, which is what earns the HIGHLIGHT coverage).
        quotes = [q for s in samples
                  if str(s.checks.get(key, "")).strip().lower() == verdict
                  for q in [str(s.evidence.get(key) or "").strip()] if q]
        grounded = next((q for q in quotes if _quote_supports(item, verdict, q, body, cut=cut)), None)
        if grounded is not None:
            evidence[key] = grounded
            if verdict == "yes":
                grounded_yes.add(key)
        elif quotes:
            evidence[key] = quotes[0]
    concerns = dedupe_concerns(sorted({c.strip() for s in samples for c in (s.concerns or []) if c and c.strip()}))[:5]
    return rubric, evidence, concerns, grounded_yes


def _overstatements(llm: Any, *, claims: list[str], index: PaperChunkIndex) -> list[str]:
    """RIGOURATE: abstract headline claims the body does not support."""
    passages = "\n".join(
        f"[claim: {c[:80]}]\n" + "\n".join(index.top_chunks(c, 3)) for c in claims
    )
    prompt = qp.OVERSTATEMENT_PROMPT.format(claims="\n".join(f"- {c}" for c in claims), passages=passages)
    parsed = llm.pydantic_prompt(prompt=prompt, pydantic_model=qp.OverstatementLLMResponse)
    return [o.strip() for o in (parsed.overstatements or []) if o and o.strip()][:5]


def _shadow_claim_scores(claims: list[str], index: PaperChunkIndex, model_name: str) -> dict[str, float] | None:
    """Shadow A/B over the same retrieved evidence; None when the encoder is unavailable."""
    from zotero_summarizer.services.model.claim_checker import get_claim_checker

    evidences = ["\n".join(index.top_chunks(c, 3)) for c in claims]
    probs = get_claim_checker(model_name).score(claims, evidences)
    if probs is None:
        return None
    LOGGER.info("shadow claim-check (%s) support probs: %s",
                model_name, ", ".join(f"{p:.2f}" for p in probs))
    return {c: round(p, 4) for c, p in zip(claims, probs)}


def _advisory_result(stage: str, run: Callable[[], _T]) -> _T | None:
    for attempt in (1, 2):
        try:
            return run()
        except Exception as exc:  # noqa: BLE001 — no advisory failure can erase a completed rubric
            if attempt == 2 or not is_transient_inference_failure(exc):
                LOGGER.warning("%s failed (%s); keeping rubric", stage, type(exc).__name__)
                return None
            LOGGER.info("%s transient failure (%s); retrying once", stage, type(exc).__name__)
            sleep(0.5)


def _advisory_fields(digest: dict[str, Any], body: str, llm: Any, *, shadow_model: str | None,
                     reporter: Any) -> dict[str, Any]:
    claims = [str(digest.get("tldr") or "")] + [str(x) for x in (digest.get("key_findings") or [])]
    claims = [c for c in claims if c.strip()][:4]
    if reporter is not None:
        reporter.phase("quality_overstate", is_call=True)
    if not claims:
        return {}
    index = _advisory_result("claim evidence index", lambda: PaperChunkIndex(body))
    flags = _advisory_result("overstatement", lambda: _overstatements(llm, claims=claims, index=index)) if index is not None else None
    fields: dict[str, Any] = {"overstatements": flags or [], "overstatement_check": "ok" if flags is not None else "failed"}
    if shadow_model is not None:
        scores = _advisory_result("shadow claim-check", lambda: _shadow_claim_scores(claims, index, shadow_model)) if index is not None else None
        fields.update(claim_support_probs=scores or {}, shadow_claim_check="ok" if scores is not None else "failed")
    return fields


def _self_verify(llm: Any, *, spec: pc.ChecklistSpec, rubric: dict[str, str],
                 evidence: dict[str, str], grounded_yes: set[str], body: str) -> set[str]:
    """Re-check critical MET items against the same source body as the rubric.

    A short quote is a locator, not the whole evidence for a compound criterion.
    One existing verification call returns keys to demote; omitted keys retain
    their first-pass verdict (only explicit ``reject`` overturns it).
    """
    critical_met = [it for it in spec.items
                    if it.critical and rubric.get(it.key) == "yes"
                    and it.key in grounded_yes and (evidence.get(it.key) or "").strip()]
    if not critical_met:
        return set()
    items_block = "\n".join(
        f'- {it.key}: CRITERION="{it.question}" QUOTE="{evidence[it.key].strip()}"'
        for it in critical_met
    )
    resp = llm.pydantic_prompt(
        prompt=paper_block(body) + qp.SELF_VERIFY_PROMPT.format(items=items_block),
        pydantic_model=qp.SelfVerifyResponse,
    )
    return {it.key for it in critical_met
            if str(resp.verdicts.get(it.key, "confirm")).strip().lower() == "reject"}


# A partial read cannot establish absence from silence. Admit explicit omissions
# tied to a checklist topic, not a generic negative anywhere in the quotation.
_ABSENCE = re.compile(
    r"\b(?:no(?![ -](?:only|more|less|later|earlier)\b)|without|lack(?:s|ed|ing)?(?: of)?)\s+([^,;.!?\n]+)"
    r"|(?:^|[,;.!?\n])([^,;.!?\n]+?)\s+(?:(?:is|are|was|were|has|have)\s+not\s+"
    r"(?:reported|available|provided|performed|included|described|used|released|given|stated|evaluated)\b"
    r"|(?:is|are|was|were)\s+(?:absent|unavailable|omitted)\b)", re.I,
)
_GENERIC_TERMS = set("analysis assess clear clearly data describe detail does enough evidence full given include "
                     "level method model name only paper perform relevant report result show stated study test used work".split())


def _topic_terms(text: str) -> set[str]:
    return {word.rstrip('s') for word in re.findall(r"[a-z]{4,}", text.lower())} - _GENERIC_TERMS


def partial_negative_supported(item: pc.ChecklistItem, quote: str) -> bool:
    """Conservative lexical screen, not semantic entailment; ambiguous means abstain."""
    topics = _topic_terms(f"{item.key} {item.question}")
    aliases = _PATTERNS.get(item.key)
    for match in _ABSENCE.finditer(quote):
        scope = re.split(r"\b(?:and|but|although|while|whereas|because)\b", match[1] or match[2], maxsplit=1, flags=re.I)[0]
        subject = ' '.join(scope.split()[:5])
        if topics & _topic_terms(subject) or (aliases and aliases.search(subject)):
            return True
    return False


def _quote_supports(item: pc.ChecklistItem, verdict: str, quote: str, body: str, *, cut: bool) -> bool:
    if verdict == "no" and cut:
        # Fuzzy matching can admit an inserted "not"; a negative needs an exact source span.
        return partial_negative_supported(item, quote) and quote_is_grounded(quote, body)
    return quote_is_grounded(quote, body, fuzzy=True)


def _assessed_votes(votes: dict[str, str], evidence: dict[str, str], *, spec: pc.ChecklistSpec,
                    body: str, demoted: set[str], cut: bool) -> dict[str, str]:
    assessed = {}
    for item in spec.items:
        key = item.key
        verdict = votes.get(key, "na")
        if key in demoted:
            assessed[key] = "no"
        elif (not cut and verdict in {"no", "na"}) or (
            verdict in {"yes", "no"} and _quote_supports(item, verdict, str(evidence.get(key) or ""), body, cut=cut)
        ):
            assessed[key] = verdict
        else:
            assessed[key] = "not_assessed"
    return assessed


def _sample_bands(samples: list[qp.RubricLLMResponse], *, spec: pc.ChecklistSpec,
                  settled: dict[str, str], jev_evidence: dict[str, str], has_red_flag: bool,
                  assess: Callable[[dict[str, str], dict[str, str]], dict[str, str]]) -> list[str]:
    bands = []
    for sample in samples:
        votes = {key: str(vote).strip().lower() for key, vote in sample.checks.items()}
        evidence = {key: quote for key, quote in sample.evidence.items() if key not in settled}
        assessed = assess({**votes, **settled}, {**evidence, **jev_evidence})
        yes = {key for key, vote in assessed.items() if vote == "yes"}
        bands.append(pc.coverage_grade(spec, assessed, yes, has_red_flag=has_red_flag).band)
    return bands


def evaluate_quality(
    *, title: str, full_text: str, sections: list[dict[str, Any]], digest: dict[str, Any] | Callable[[], dict[str, Any]],
    llm: Any, max_chars: int, paper_type: str | None = pc.PaperType.GENERIC_EMPIRICAL.value,
    prestige_score: float | None = None, prestige_known: bool = False,
    prestige_floor: float | None = None, self_consistency_runs: int = 3, exemplars: str = "",
    shadow_claim_check: bool = False, claim_check_model: str = "flan-t5-large",
    self_verification: bool = False, reporter: Any = None, sub_concurrency: int = 1,
    jev_target: jev.Target | None = None,
) -> QualityEval:
    """Compute the reference-free quality verdict, judging the paper against the
    recognized reporting/appraisal standard for its ``paper_type`` (a review is NOT
    judged on ablations/leakage). The band is derived from CHECKLIST COVERAGE, not an
    LLM number. ``prestige_*`` are accepted for call-site compatibility but no longer
    affect the quality band — prestige is a ranking signal, not a reporting-quality
    one. Omitted type retains the legacy ASSUMED generic-empirical mode; it is not
    a verified type finding. Explicit None/invalid type stays ungraded unknown.
    Rubric and self-verification errors propagate; advisory claim checks do not."""
    # A missing/failed type assessment cannot license an empirical checklist.
    try:
        resolved = pc.PaperType(paper_type or "").value
    except ValueError:
        return QualityEval(quality_band="uncertain", basis="not_assessed")

    # Non-paper (web article / blog / news): no scientific reporting standard applies,
    # so SHORT-CIRCUIT the rubric — no A–D grade, no red flags, zero LLM calls. The
    # digest still summarizes it and the triage stage already scored its relevance;
    # ``basis='non_paper'`` tells the UI to show "relevance read, not a research paper".
    if resolved == pc.PaperType.NON_PAPER.value:
        return QualityEval(
            quality_band="", grade="", basis="non_paper", paper_type=resolved,
            coverage_standard="Not a research paper — relevance only", confidence=0.0,
        )
    spec = pc.spec_for(resolved)

    # Budget-aware selection (referee-critical sections + ranked chunks); the
    # structural checks below still see the FULL text — only the LLM-fed body is curated.
    body = select_review_text(sections, full_text or "", budget=max_chars)
    cut = len(full_text or "") > max_chars
    read_fraction = len(body) / len(full_text) if full_text else None
    signals, structural_flags = _structural(sections, full_text or "")
    # Fire each structural red flag ONLY when its criteria family is active for this
    # paper type: the clinical patient-split flag (CLIN) must not fire on a non-clinical empirical
    # paper, the leakage flag (EMP) not on a review. Replaces the coarse "any structural flag
    # on any EMP-family type" gate that leaked the clinical flag onto technical ML papers.
    red_flags = [msg for fam, msg in structural_flags if fam in spec.families]
    item_keys = [it.key for it in spec.items]
    settled, jev_evidence, jev_grounded, jev_audit = {}, {}, set(), None
    if jev_target is not None:
        from zotero_summarizer.services.library._review_attempt import current_paper

        keys = [k for k in item_keys if not (k == "baselines" and resolved == pc.PaperType.DATASET_BENCHMARK.value)]
        started = perf_counter()
        result = _jev_checklist.settle(jev_target, keys, body, title)
        _jev_checklist.record_journal(current_paper(), keys, result, seconds=perf_counter() - started,
                                      usd_estimate=0.0 if jev_target.engine == 'local' else None, body=body)
        settled, jev_evidence, jev_grounded, jev_audit = result
    llm_items = [it for it in spec.items if it.key not in settled] or list(spec.items)  # never an empty LLM rubric
    if len(llm_items) == len(spec.items):
        settled, jev_evidence, jev_grounded = {}, {}, set()
    items_block = "\n".join(f"- {it.key}: {it.question}" for it in llm_items)
    if reporter is not None:
        reporter.phase("quality_rubric", total=max(1, self_consistency_runs))
    rubric_prompt = paper_block(body) + qp.QUALITY_RUBRIC_PROMPT.format(
        title=title or "(hidden)",
        structural=", ".join(k for k, v in signals.items() if v) or "none detected",
        items=items_block, exemplars=(exemplars + "\n\n") if exemplars else "",
    )
    samples = _run_rubric(llm, rubric_prompt, runs=self_consistency_runs, reporter=reporter,
                          sub_concurrency=sub_concurrency)
    rubric, evidence, concerns, grounded_yes = _aggregate_rubric(samples, llm_items, body, cut=cut)
    rubric.update(settled)
    evidence.update(jev_evidence)
    grounded_yes |= jev_grounded

    # Self-verification (second pass): overturn over-claimed CRITICAL "met" items so a
    # rejected one becomes a missing critical (demotes the band). Runs BEFORE the
    # per-sample/coverage banding so the correction propagates to both.
    demoted: set[str] = set()
    if self_verification:
        if reporter is not None:
            reporter.phase("quality_verify", is_call=True)
        demoted = _self_verify(llm, spec=spec, rubric=rubric, evidence=evidence,
                               grounded_yes=grounded_yes, body=body)
        for k in demoted:
            rubric[k] = "no"
            grounded_yes.discard(k)

    if reporter is not None:
        reporter.finish("quality_rubric")  # the wait for the digest below is not rubric work
    digest = digest() if callable(digest) else digest  # the review runs this layer alongside the digest; wait for it only here
    advisory = _advisory_fields(digest, body, llm, reporter=reporter,
                                shadow_model=claim_check_model if shadow_claim_check else None)

    # Structural leakage red_flags (EMP-only) are HARD. Overstatements are advisory only
    # (#189/#194: stored flags precision 0.03 on 132 hand-labelled claims), so they never
    # move the band, the grade or any decision.
    has_red_flag = bool(red_flags)
    # Neither a partial nor a whole-read sample can borrow another vote's evidence.
    assess = partial(_assessed_votes, spec=spec, body=body, cut=cut, demoted=demoted)
    per_sample = _sample_bands(samples, spec=spec, settled=settled, jev_evidence=jev_evidence,
                               has_red_flag=has_red_flag, assess=assess)
    rubric = assess(rubric, evidence)
    coverage = pc.coverage_grade(spec, rubric, grounded_yes, has_red_flag=has_red_flag)
    agreed = len(set(per_sample)) == 1
    band = coverage.band if agreed else "uncertain"
    agreement = per_sample.count(coverage.band) / len(per_sample) if per_sample else 0.0
    confidence = round(agreement * (0.7 if advisory.get("overstatements") else 1.0), 2)
    if len(per_sample) < 2:  # one pass cannot show agreement: never report full confidence
        confidence = min(confidence, _SINGLE_PASS_CONFIDENCE)
    domain = "clinical_bio" if _CLINICAL.search(full_text or "") else ("agentic" if _AGENTIC.search(full_text or "") else "general")

    return QualityEval(
        quality_band=band, grade=coverage.grade, rubric=rubric, evidence=evidence,
        red_flags=dedupe_concerns(red_flags + concerns),
        claim_grounding_rate=0.0,  # filled by the faithbench aspect track (Phase 5)
        confidence=confidence, passes_agreed=per_sample.count(coverage.band), passes_total=len(per_sample),
        domain=domain, paper_type=resolved,
        coverage_standard=" / ".join(name for name, _ in spec.standards),
        coverage_met=coverage.met, coverage_applicable=coverage.applicable,
        assessed_total=len(spec.items), read_fraction=read_fraction,
        coverage_fraction=coverage.fraction, missing_critical=coverage.missing_critical,
        self_verification_demoted=sorted(demoted), jev=jev_audit, **advisory,
    )
