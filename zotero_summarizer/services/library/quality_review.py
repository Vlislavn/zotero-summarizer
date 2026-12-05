"""Condensed paper-digest assessment for the deep-review path.

Fetches nothing itself — the caller (``services.library.deep_review``) supplies the
already-extracted full text and asks the reasoning LLM for a condensed, scannable
digest (the user's 7-point investigation + a referee-grade quality call), judged on
the paper's own merits and personalised to the user's research goals.

Genuine errors (LLM failure, malformed JSON) propagate to the caller — the feeds
background loop records them per-row rather than inventing a fake review.
"""
from __future__ import annotations

from typing import Any

from zotero_summarizer.models import GoalsConfig, PaperDigest
from zotero_summarizer.models.digest_generation import (
    PaperDigestGeneration, FeedDigestGeneration, _ASSESSMENT_FIELDS, _GENERATION_FIELDS,
)
from zotero_summarizer.integrations.llm import build_response_format
from zotero_summarizer.services._common import to_text
from zotero_summarizer.services.llm.json_response import extract_json_blob
from zotero_summarizer.services.library._digest_verification import DigestSourceRejected, DigestVerifierUnavailable
from zotero_summarizer.services.library import _digest_audit
from zotero_summarizer.services.library._prompt_security import paper_block, untrusted_input
from zotero_summarizer.services.library._review_text import select_review_text

# Reinforced-retry suffix: a reasoning model (e.g. a remote endpoint) occasionally
# emits a digest with out-of-range scores (0) or malformed JSON. Re-ask once, strictly,
# before propagating the error to the caller's per-item boundary.
_STRICT_RETRY_SUFFIX = (
    "\n\nIMPORTANT: your previous reply was not valid. Return ONE JSON object only "
    "(no prose, no code fences). Every score field (soundness/novelty/significance/"
    "reproducibility/clarity) MUST be an integer from 1 to 5 — never 0. Include "
    "all reading-action and writing fields explicitly. Reading action MUST be read, skim or skip. "
    "Read/skim need a concrete "
    "reason, exact target, positive minute estimate, and original-only value."
)


class DigestGenerationFailed(ValueError):
    """A returned digest cannot satisfy the publication schema."""

    def __init__(self, message):
        reasons = {
            "digest omitted required reading or writing assessment": "digest_fields_missing",
            "digest omitted required review content": "digest_fields_missing",
            "new digest requires an explicit writing assessment": "digest_writing_assessment_missing",
            "digest reading action must be read, skim or skip": "digest_reading_action_invalid",
            "read/skim requires a reason and exact target": "digest_reading_target_missing",
            "read/skim requires original-only value and positive minutes": "digest_original_value_missing",
        }
        self.reason_code = reasons.get(message, "digest_schema_invalid")
        super().__init__(message)


def _decoder_kwargs(response_model, response_format):
    if not response_format:
        return {}
    selected = build_response_format(response_model) if response_format.get('type') == 'json_schema' else response_format
    return {'response_format': selected}


def _coerce_digest(raw: Any) -> PaperDigest:
    """Build a ``PaperDigest`` from an LLM reply, salvaging prose-embedded/fenced JSON.
    Raises ``ValidationError``/``ValueError`` when the reply can't yield a valid digest."""
    try:
        digest = raw if isinstance(raw, PaperDigest) else PaperDigest.model_validate(extract_json_blob(to_text(raw)))
    except ValueError as exc:
        raise DigestGenerationFailed(str(exc)) from exc
    if not set(_ASSESSMENT_FIELDS) <= digest.model_fields_set:
        raise DigestGenerationFailed("digest omitted required reading or writing assessment")
    if not set(_GENERATION_FIELDS) <= digest.model_fields_set:
        raise DigestGenerationFailed("digest omitted required review content")
    if digest.writing_friction is None:
        raise DigestGenerationFailed("new digest requires an explicit writing assessment")
    if digest.read_decision not in {"read", "skim", "skip"}:
        raise DigestGenerationFailed("digest reading action must be read, skim or skip")
    if digest.read_decision in {"read", "skim"}:
        if not digest.read_why.strip() or not any(part.strip() for part in digest.read_parts):
            raise DigestGenerationFailed("read/skim requires a reason and exact target")
        if not digest.original_value.strip() or not (digest.estimated_read_minutes or 0) > 0:
            raise DigestGenerationFailed("read/skim requires original-only value and positive minutes")
    return digest


def _verify_generated_digest(
    digest: PaperDigest, text: str, verifier: Any, generator: Any, goals: str, *, attempt: dict,
    claims: list[str] | None = None,
) -> Any:
    from zotero_summarizer.services.library._digest_verification import verify_digest
    from zotero_summarizer.services.library._review_attempt import record

    only = {} if claims is None else {'only_claims': claims}
    try:
        checks = verify_digest(digest, text, verifier, research_goals=goals, **only)
    except DigestVerifierUnavailable:
        attempt['unavailable_routes'] = ['primary']
        if verifier is generator:
            raise
        record('verifier_fallback', {'availability': 'generator_fallback'}, kind='identity')
        attempt['verifier_route'] = 'generator_fallback'
        checks = verify_digest(digest, text, generator, research_goals=goals, **only)
    attempt['verifier_repairs'] = getattr(checks, '_repair_attempts', 0)
    return checks

# Writing criteria for SHORT analytic prose (scientific-writing: precision, claim strength, full
# sentences; writing-shape: one job per sentence, ground terms, cut what does not earn its place).
# Contains no format braces: it is spliced into the ``str.format`` digest template.
_WRITING_RULES = (
    "### WRITING RULES — every text field (tldr, verdict, read_why, original_value, relevance, "
    "controversies, impact, unknown_unknowns, executive_summary, methods, limitations, key_strength, "
    "key_weakness, industry_impact, academy_impact) and every list item\n"
    "- One job per sentence: one idea, subject first, active voice, concrete nouns and verbs, at most 25 words. "
    "This refines the length caps and never licenses extra sentences.\n"
    "- Every sentence adds a fact no other field holds. `tldr` is the headline: never paraphrase it, the title, "
    "or the abstract's own sentences in another field; take the fact from the paper body (a mechanism, a number, "
    "a stated limit). Fields must not echo each other (verdict is not tldr; key_strength is not verdict; "
    "relevance is not impact).\n"
    "- Ground each term at its first use in a field: a field is read alone, so give a coined name or abbreviation "
    "a short plain-words gloss, or use the plain description instead; never lean on a term only another field defines.\n"
    "- Precise claim strength: state each claim at the strength the paper gives it (shows only for tested "
    "results, suggests for indirect evidence, the authors argue for untested claims); no causal wording for "
    "correlational results; attach the number and its comparator when the text gives them; no vague quantifiers "
    "(significantly, substantially, many) without a number.\n"
    "- Prose, not notes: each text field is a complete grammatical sentence, never a fragment or keyword string; "
    "list items are parallel (same grammatical form, one self-contained fact each).\n"
    "- Cut what does not earn its place: no filler openers (\"This paper...\", \"The authors present a novel...\"), "
    "no hedging boilerplate (\"it is worth noting\", \"may potentially\"), no praise words (novel, comprehensive, "
    "robust, state-of-the-art) unless a measured claim backs them. An empty field beats padding.\n\n"
)

# Fallback when goals.yaml has no `prompts.paper_digest`. A referee-grade digest
# (NeurIPS/ICLR rubric) condensed into scannable fields, personalised to the
# reader's goals. Brevity is enforced hard — a note, not a wall of text — and
# every judgement must be grounded in the paper's own evidence (no confabulation).
_DEFAULT_DIGEST_PROMPT = (
    "You are a meticulous peer reviewer (NeurIPS/ICLR calibre). Read the paper's full "
    "text and produce a CONDENSED, scannable referee digest the reader will skim months "
    "from now.\n\n"
    "### ANTI-FABRICATION — the single most important rule\n"
    "Write ONLY numbers, percentages, metrics, dataset names, URLs and named entities that "
    "appear VERBATIM in the paper text above. Before you write ANY number or percentage, "
    "confirm it is literally present in the text; if it is not there, DO NOT write it. "
    "If the paper reports no quantitative results (e.g. a perspective/position paper), then "
    "`key_findings` MUST be qualitative or empty — NEVER invent statistics like '45%' or "
    "'2x' to fill it. A digest that leaves a field empty is GOOD; a digest with even one "
    "invented number, link, or result is a FAILURE worse than an empty one. When unsure "
    "whether a detail is in the paper, omit it.\n\n"
    "Ground EVERY judgement in the paper's own evidence; if the text does not support a "
    "field, leave it empty (\"\") or neutral. Be terse: each text field is ONE short sentence "
    "(<=25 words), except `executive_summary` (below); lists hold at most 3 brief bullets.\n\n"
    + _WRITING_RULES +
    "The reader's research goals: {research_goals}\n\n"
    "Title: {title}\n\nFull text: {full_text}\n\n"
    "Review like a referee: pin down the main CONTRIBUTION, weigh the EVIDENCE behind "
    "the central claim, compare NOVELTY against prior work, and judge whether the "
    "experiments actually support the conclusions. Then return a single strict JSON "
    "object with these fields:\n"
    '- "tldr": the paper\'s main contribution in one sentence.\n'
    '- "verdict": a one-line referee summary judgement (what it does + how convincingly).\n'
    "Start at `skip`. Use `read` ONLY if all hold: direct active-goal support; the "
    "original may change a current decision; compression loses important nuance; evidence "
    "is strong; avoidable writing friction is not high; and the contribution is not redundant. Otherwise skim/skip.\n"
    '- "read_decision": exactly one of "read", "skim", "skip".\n'
    '- "read_why": Give one sentence tying the decision to a concrete, positive fact the paper reports '
    "and to the reader's goals. For skip, explain why that reported fact means the original adds little value "
    "now for those goals; do not state the recommendation on its own. Put omissions and defects in "
    "key_weakness, limitations, or writing_reasons, not here.\n"
    '- "read_parts": 1-4 exact section/figure/table/appendix/code locators for skim/read; [] for skip.\n'
    '- "skip_parts": low-value parts safe to ignore ([] if none).\n'
    '- "estimated_read_minutes": total minutes for the recommended action (null if unknown).\n'
    '- "original_value": what opening the original adds beyond this digest ("" for skip).\n'
    "Audit avoidable writing friction independently before choosing the reading action: "
    "definitions/intuition before dependency; reconstructable input/state -> transformation -> output; "
    "one axis per taxonomy; signposted abstraction shifts; explained essential terminology; editorial "
    "coherence; and clear separation of prior evidence, proposals, findings and speculation. "
    "Do not penalize advanced mathematics, unfamiliar topics or a reader's knowledge gap. "
    "Scientific support and writing polish are separate; poor writing is not weak science. "
    "Flag only concrete text-grounded exposition failures, not difficulty alone. "
    "For high friction, explain the valuable idea cleanly in the digest and target only useful original sections.\n"
    '- "writing_friction": exactly "low" (no material obstacles), "moderate" (local obstacles), '
    'or "high" (recurring or central missing exposition links).\n'
    '- "writing_reasons": at most 3 concrete failures with text/section anchors '
    '(required for moderate/high; [] for low).\n'
    '- "relevance": how it connects to the reader\'s research goals above (one sentence; "" if none).\n'
    '- "controversies": the most debatable claim and why it is contestable (one sentence; "" if none).\n'
    '- "impact": likely effect on the field if the claims hold (one sentence).\n'
    '- "unknown_unknowns": a non-obvious consequence of stated paper facts (one sentence). '
    'When uncertainty matters, state what the reported evidence does not establish, rather than '
    'hypothesizing a new failure or risk. Do not imply that described safeguards are absent.\n'
    '- "implementation": concrete reusable steps/artifacts only (<=3 bullets; [] if unsupported).\n'
    '- "executive_summary": the reader\'s answer to "what do the authors actually propose, and what came of it?" '
    "First collect five facts from the body of the text, then write one 3-5 sentence paragraph in this order: (1) the problem; "
    "(2) what the authors propose or build, named concretely, with the mechanism rather than the headline; (3) the headline "
    "result, with a number only if it is in the text; (4) what the authors conclude; (5) the main caveat they state, as its own "
    "sentence. Before keeping a sentence, test it: if it repeats or paraphrases `tldr`, `verdict`, the title, the abstract's "
    "headline sentences or another sentence here (for example a result already given in (3)), replace it with a different "
    "fact from the body or drop it. Apply the writing rules above to every sentence.\n"
    '- "key_findings": up to 5 concrete findings, each with its metric/number when stated (list of short strings).\n'
    '- "methods": the procedure in order — what the authors built or did and how it works, the data and how it was '
    'prepared, the training or evaluation setup — as up to 3 sentences, one fact group per sentence, each at most '
    '25 words (split a longer one; never chain items with commas).\n'
    '- "limitations": the stated limitations and the most material gaps, in one sentence.\n'
    '- "industry_impact": likely effect on industry/practice in one short line ("" if none).\n'
    '- "academy_impact": likely effect on academic research in one short line ("" if none).\n'
    '- "parameters": a JSON object of technical parameters extracted VERBATIM from the full text — '
    '"dataset" (name(s) + scale, one clause), "baselines" (<=3 named comparison methods), '
    '"sample_size" (the reported N/cohort/epochs as a short string), "metrics" (<=3 comparisons, '
    'each one plain sentence of the form `<system> vs <comparator> on <benchmark or metric>: <value> vs <value>`: '
    'the paper\'s own system first, named as the paper names it, then ONE comparator, with the value each scored; '
    'values only as the text states them; drop an item whose comparator or either value the text does not give, '
    'never guess it; the writing rules above apply), "architecture" (model/system architecture in one '
    'clause), "external_validation" (true/false/omit — was it validated on an external/out-of-sample '
    'set?). OMIT any field the paper does not state; an empty/omitted field is correct, an invented '
    'one is a failure. Set "parameters" to null for non-empirical papers (perspectives, surveys).\n'
    '- "key_strength": the single strongest aspect, grounded in the text (one clause).\n'
    '- "key_weakness": the single most material limitation or threat to validity (one clause).\n'
    '- "grade": overall quality A (excellent)/B (solid)/C (borderline)/D (weak).\n'
    '- "soundness": integer 1-5 — are methods and claims supported by the evidence?\n'
    '- "novelty": integer 1-5 — new versus prior work.\n'
    '- "significance": integer 1-5 — importance of the problem and result.\n'
    '- "reproducibility": integer 1-5 — code/data/detail sufficient to reproduce.\n'
    '- "clarity": integer 1-5 — how clearly it is written.\n'
    '- "confidence": number 0-1 — your confidence in this assessment.\n'
    "Single JSON object only, start {{ end }}."
)


def _digest_prompt(template: str, title: str, text: str, goals: str, focus_prompt: str) -> str:
    supplied_source_rule = (
        "The original source is already supplied. Acquisition and authentication are operational "
        "states owned by the caller, not scientific claims to invent in the digest. "
        "Review the supplied evidence; do not claim it was never retrieved. "
        "Source-stated limitations of external resources may still be reported faithfully.\n\n"
    )
    prompt = paper_block(text) + supplied_source_rule + template.format(
        title=untrusted_input(title or "Untitled"), full_text="(the paper text is given at the start of this message)",
        research_goals=untrusted_input(goals),
    )
    if focus_prompt:
        prompt += (
            f"\n\nReader's focus note: {untrusted_input(focus_prompt)}\n"
            "Please adjust your review emphasis to highlight or downplay aspects matching this focus."
        )
    return prompt


def _verification_attempt(digest: PaperDigest, correction: bool) -> dict:
    payload = _digest_audit.digest_contract_payload(digest)
    return {'digest_sha256': _digest_audit.canonical_hash(payload),
            'correction': correction, 'verifier_route': 'primary'}


def _verification_tools(source_text: str, verifier: Any, llm: Any, goals: str, response_format: Any, template: str) -> tuple[Any, Any]:
    """``(verify(digest, attempt, claims=None), call(prompt, model))`` bound to one review's source and clients."""
    from zotero_summarizer.services.library._field_repair import _REPAIR_INSTRUCTIONS
    from zotero_summarizer.services.library._review_attempt import observed_client

    def verify(digest, attempt, claims=None):
        return _verify_generated_digest(digest, source_text, verifier, llm, goals, attempt=attempt, claims=claims)

    def call(prompt, model, *, reasoning=True):
        # first repair attempt: the no-reasoning verifier-class client; the escalation uses the digest client
        return observed_client(llm if reasoning else verifier, 'correction', journal_template=(template, _REPAIR_INSTRUCTIONS)).pydantic_prompt(
            prompt=prompt, pydantic_model=model, **_decoder_kwargs(model, response_format))

    return verify, call


def _verified_or_repaired(digest: PaperDigest, lineage: list[dict], prompt: str, verify: Any, call: Any,
                          source_text: str, *, repeated_escalation: Any = None) -> tuple[PaperDigest, Any]:
    """Verify ``digest``; on a source rejection repair only the rejected fields (#130).
    ``lineage`` is extended with the correction attempt when a repair ran."""
    from zotero_summarizer.services.library._field_repair import omit_unsubstantiated_ties, repair_digest

    prepared = omit_unsubstantiated_ties(digest, source_text, lineage[-1])
    if prepared is not digest:
        digest = prepared
        lineage[-1].update(_verification_attempt(digest, False))
    try:
        return digest, verify(digest, lineage[-1])
    except DigestSourceRejected as exc:
        lineage[-1].update(outcome='support_not_established', failure_kind=exc.failure_kind)
        lineage.append(_verification_attempt(digest, True))
        before, repair_log = digest, {}
        digest, checks, not_established = repair_digest(
            digest, exc, prompt=prompt, call=call, verify=lambda d, claims: verify(d, lineage[-1], claims),
            log=repair_log, source_text=source_text, repeated_escalation=repeated_escalation)
        lineage[-1].setdefault('verifier_repairs', 0)  # no verify call may have succeeded on this row
        adjusted = {f: [getattr(before, f), getattr(digest, f)] for f in ('read_decision', 'writing_friction')
                    if getattr(before, f) != getattr(digest, f)}
        lineage[-1].update(digest_sha256=_verification_attempt(digest, True)['digest_sha256'],
                           not_established_fields=not_established, **repair_log, **({'adjusted_fields': adjusted} if adjusted else {}))
        return digest, checks


def assess_digest(
    *, title: str, full_text: str, config: GoalsConfig, llm: Any, focus_prompt: str = "",
    max_chars: int | None = None, prefix: bool = False, response_format: dict[str, Any] | None = None,
    verifier_llm: Any = None, verification_text: str | None = None,
    verification_audit: dict[str, Any] | None = None,
    feed_context: Any = None, feed_out: dict | None = None,
) -> PaperDigest:
    """Condensed paper digest (quality + the user's 7-point investigation) from
    the full text (must be non-empty). Personalised to ``config.research_goals``.
    When ``focus_prompt`` is set, the reviewer emphasises or de-emphasises aspects
    the user highlighted before running the review. ``max_chars`` overrides the
    text cap (the deep_review orchestrator passes a smaller cap for the local tier).
    ``prefix=True`` skips budget-aware chunk ranking and uses a naive ``[:cap]``
    slice — the A/B baseline (``chunk_strategy=prefix``); the default keeps the
    section-aware + BM25 ranking in ``select_review_text``. ``response_format`` (from
    ``build_response_format``) switches to decoder-level JSON Schema constraint —
    pass it only when the provider advertises ``structured_output`` (vLLM-style); it's
    a no-op fall-through to the prompt-level path when None. ``verification_text``
    supplies original paper text when generation uses map notes; otherwise the
    selected generation text is also the verification source. ``verification_audit``
    is cleared before work and receives only the accepted existing checks and their
    original-source provenance, without another model call."""
    from zotero_summarizer.services.library._source_admission import admit_source
    from zotero_summarizer.services.library._review_attempt import identity, journal_rule, observed_client, output_retry_stages, record

    if verification_audit is not None:
        verification_audit.clear()
    if feed_context is not None:
        from zotero_summarizer.services.library._feed_assessment import prepare_context
        feed_context = prepare_context(feed_context, feed_out)
    record('config', identity(config.model_dump_json()), kind='identity')
    admit_source(full_text if verification_text is None else verification_text, title=title)
    template = config.prompts.paper_digest or _DEFAULT_DIGEST_PROMPT
    cap = int(max_chars if max_chars is not None else config.quality_review.max_text_chars)
    # Budget-aware selection instead of a blind prefix slice. ``full_text`` here is
    # the onprem-markdown extraction (a different backend than the fitz section
    # parser), so we curate over it WITHOUT section hints — chunk-ranking keeps the
    # digest 100% onprem-sourced and self-consistent. Byte-identical to
    # ``full_text[:cap]`` for papers that fit; relevant chunks (not a blind prefix)
    # for those that exceed the cap (see services/library/_review_text.py).
    # ``prefix`` bypasses ranking for the naive-truncate A/B baseline.
    if verification_audit is None:
        text = full_text[:cap] if prefix else select_review_text([], full_text, budget=cap)
        source_text = text if verification_text is None else verification_text
    else:
        text, source = _digest_audit.source_context(full_text, cap, prefix=prefix, verification_text=verification_text)
        source_text = source['selected_text']
    record('generated_notes' if verification_text is not None else 'selected_original', text)
    if not text.strip() or not source_text.strip():
        raise ValueError("Digest assessment requires non-empty source text")
    goals = "; ".join(g for g in (config.research_goals or []) if str(g).strip()) or "(not specified)"
    prompt = _digest_prompt(template, title, text, goals, focus_prompt)
    # onprem/remote returns the raw (often empty or out-of-range) string when its own
    # parser can't build the model; ``_coerce_digest`` salvages prose-embedded/fenced
    # JSON (mirrors services/triage/summarization). A reasoning model occasionally
    # malforms (e.g. all scores 0) — re-ask ONCE strictly before giving up. If the retry
    # also fails, the error RAISES, caught at deep_review's per-item boundary and surfaced
    # (never a fabricated review). ``response_format`` (decoder-level constraint) makes a
    # parse failure rare on a supporting endpoint, but the retry still re-asks with it.
    response_model = PaperDigestGeneration
    extra = _decoder_kwargs(response_model, response_format)
    if feed_context is not None:
        from zotero_summarizer.services.library import _feed_assessment
        response_model = FeedDigestGeneration
        prompt, extra = _feed_assessment.response_contract(prompt, response_format, feed_context)

    def coerce(raw):
        digest = _coerce_digest(raw)
        if feed_context is not None:
            if not isinstance(raw, response_model):
                raw = response_model.model_validate(raw.model_dump(exclude_unset=True) if isinstance(raw, PaperDigest)
                                                    else extract_json_blob(to_text(raw)))
            return raw
        return digest

    parse_retry = False
    try:
        digest = coerce(observed_client(llm, 'generator', journal_template=template).pydantic_prompt(
            prompt=prompt, pydantic_model=response_model, **extra))
    except ValueError:
        journal_rule('digest', lambda: {'status': 'rejected', 'reason': 'generation_parse_failed'})
        parse_retry = True
        prompt += _STRICT_RETRY_SUFFIX
        retry = observed_client(llm, 'generator_parse_retry', journal_template=(template, _STRICT_RETRY_SUFFIX)).pydantic_prompt(
            prompt=prompt, pydantic_model=response_model, **extra,
        )
        digest = coerce(retry)
    digest = digest.model_copy(update={"basis": "full_text"})
    verifier = verifier_llm or llm
    lineage = [_verification_attempt(digest, False)]
    lineage[0]['generation_parse_retry'] = parse_retry
    from zotero_summarizer.services.library import _review_failures

    verify, call = _verification_tools(source_text, verifier, llm, goals, response_format, template)
    digest, checks = _verified_or_repaired(
        digest, lineage, prompt, verify, call, source_text,
        repeated_escalation=_review_failures.escalation_memory(config, llm, source_text, response_format))
    lineage[-1]['outcome'] = 'accepted'
    if retried := output_retry_stages():  # a call hit finish_reason=length and was re-run once with a larger budget
        lineage[-1]['output_budget_retries'] = retried
    if verification_audit is not None:
        verification_audit.update(_digest_audit.build_verification_audit(digest, checks, source, lineage))
    if feed_context is not None:
        _feed_assessment.finish(digest, full_text if verification_text is None else verification_text,
                                prompt, feed_context, feed_out)
        digest = PaperDigest.model_validate(digest.model_dump(exclude={"feed_assessment"}))
    return digest
