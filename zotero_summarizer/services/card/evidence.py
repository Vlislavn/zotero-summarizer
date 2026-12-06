"""Pure projection of PDF observations and grounded checklist positives for Today."""
from __future__ import annotations

import re
from typing import Any

from zotero_summarizer import model_journal
from zotero_summarizer.services.library._jev_checklist import criterion_question
from zotero_summarizer.services.library._paper_body import _strip_references

PUBLISHED = ("prompts", "evaluation_protocol", "judge_validation", "agent_contracts", "data_released")
METHOD = ("baselines", "ablation", "uncertainty", "external_validation", "reproducibility")
_REPO = re.compile(r"https?://(?:www\.)?(?:github\.com|gitlab\.com|bitbucket\.org)/[\w.-]+/[\w.-]+", re.I)
_REGISTRY = re.compile(r"\b(?:NCT\d{8}|ISRCTN\d{8}|ACTRN\d{14}|CRD420\d{7,10})\b", re.I)
_DATA = re.compile(
    r"\b(?:(?:(?:our|the|this|supporting) )?(?:(?:generated|underlying|study|raw) )?"
    r"(?:data|datasets?) (?:are|is) (?:publicly |freely )?(?:available|archived|released|deposited)|"
    r"we (?:release|publish|deposit|provide) (?:the |our )?(?:data|datasets?))"
    r"\s+(?:(?:at|from|under|in|via|on)\s+)?(?:https?://[^\s<>]+|10\.\d{4,}/\S+|(?:GSE|PRJNA|SRP)\d+)\b",
    re.I,
)
_UNCERTAINTY = re.compile(
    r"(?:\b(?:95|99)\s*%\s*(?:confidence intervals?|CIs?)\b[^!?]{0,40}\d\s*(?:[,;–-]|\bto\b)\s*\d|"
    r"\bp\s*(?:=|<|≤)\s*0?\.\d+|\b\d+(?:\.\d+)?\s*(?:±|\+/-)\s*\d+(?:\.\d+)?)", re.I,
)
_ENDPOINT = re.compile(
    r"\b(?:AUROC|AUPRC|F1(?:-score)?|accuracy|Dice|sensitivity|specificity|BLEU|ROUGE(?:-[L12])?|"
    r"(?:adjusted )?(?:odds|hazard|risk) ratio|relative risk|mortality)\b", re.I,
)
_COMBINED_RELEASE = re.compile(r"\b(?:code|weights|implementation)\b[^.!?]{0,30}(?:\b(?:and|or)\s*|,\s*)$", re.I)
_NEGATIVE = re.compile(
    r"\b(?:not|no|never|cannot|didn.t|future work|will be|plan to|if available|on (?:reasonable )?request)\b", re.I,
)


def empty_facts(*, has_pdf: bool | None = None) -> dict:
    return {
        "fulltext": {"has_pdf": has_pdf},
        "published": {key: {"present": None} for key in PUBLISHED},
        "method_checklist": {key: {"present": None} for key in METHOD},
        "code": {"status": "unknown", "url": None},
    }


def _spans(pdf: dict) -> list[tuple[str, dict]]:
    if pdf.get("pages"):
        return [(" ".join(text.split()), {"page": i}) for i, text in enumerate(pdf["pages"], 1)]
    return [(" ".join(s["text"].split()), {"section": s["title"]}) for s in pdf.get("sections", [])]


def _observe(spans: list[tuple[str, dict]], quote: str, *, source: str, label: str | None = None) -> dict | None:
    quote = " ".join(quote.split())
    if quote:
        for span, location in spans:
            if quote in span:
                return dict(quote=quote, source=source, **({"label": label} if label else {}), **location)
    return None


def _literal_repo(body: str, pdf: dict, spans: list[tuple[str, dict]]) -> dict | None:
    for match in _REPO.finditer(body):
        url = match.group().rstrip(".")
        if observation := _observe(spans, url, source="rule", label="Repository link in paper"):
            return dict(observation, status="unclear", url=url)
    for page, links in enumerate(pdf.get("page_links", []), 1):
        for link in links:
            if match := _REPO.match(link):
                url = match.group().rstrip(".")
                return dict(quote=url, source="pdf_annotation", page=page, label="Repository link in paper",
                            status="unclear", url=url)
    return None


def _rule_span(body: str, pattern: re.Pattern, *, context: re.Pattern | None = None):
    for match in pattern.finditer(body):
        left = re.split(r"[.!?]\s", body[max(0, match.start() - 100):match.start()])[-1]
        right = re.split(r"[.!?]\s", body[match.end():match.end() + 80])[0]
        if pattern is _DATA and _COMBINED_RELEASE.search(left):
            continue
        if not _NEGATIVE.search(left + match.group() + right) and (context is None or context.search(left)):
            yield (left + match.group()).strip() if context else match.group()


def project_rules(pdf: dict[str, Any]) -> dict:
    facts = empty_facts(has_pdf=True)
    spans = _spans(pdf)
    body = " ".join(_strip_references(pdf.get("full_text") or "")[0].split())
    if code := _literal_repo(body, pdf, spans):
        facts["code"] = code
    if registry := _REGISTRY.search(body):
        if observation := _observe(spans, registry.group(), source="rule", label="Registry ID in paper"):
            facts["fulltext"]["registry_id"] = observation
    for group, key, pattern, context, label in (
        ("published", "data_released", _DATA, None, "Paper reports data availability"),
        ("method_checklist", "uncertainty", _UNCERTAINTY, _ENDPOINT, "Paper reports numeric uncertainty"),
    ):
        for quote in _rule_span(body, pattern, context=context):
            if observation := _observe(spans, quote, source="rule", label=label):
                facts[group][key] = dict(present=True, **observation)
                break
    return facts


def record_rules(paper: model_journal.Paper, facts: dict, *, seconds: float, empty: bool) -> None:
    def project() -> dict:
        observations = {"registry_id": facts["fulltext"].get("registry_id"),
                        "code": facts["code"], "data_released": facts["published"]["data_released"],
                        "uncertainty": facts["method_checklist"]["uncertainty"]}
        items = {}
        for key, observation in observations.items():
            observation = observation or {}
            source = observation.get("source")
            items[key] = dict(answer="yes" if source else "abstain", source=source,
                              page=observation.get("page"), quote=model_journal.safe_excerpt(observation.get("quote")),
                              reason=None if source else "no_grounded_rule_match")
        return dict(kind="rule", provider="local", model="evidence_rules", model_version="1",
                    prompt_schema_hash=model_journal.contract_hash("evidence-rules-v1", *(
                        pattern.pattern for pattern in (_REPO, _REGISTRY, _DATA, _UNCERTAINTY, _ENDPOINT, _COMBINED_RELEASE, _NEGATIVE))),
                    seconds=round(seconds, 3), usd_estimate=0.0,
                    decision=dict(status="abstain" if empty else "ok", items=items,
                                  reason="no_extractable_text" if empty else None, code_status=facts["code"]["status"]))

    paper.emit("evidence_rules", project)


def with_confirmed(facts: dict, pdf: dict, settled: tuple) -> dict:
    verdicts, quotes, grounded, audit = settled
    spans = _spans(pdf)
    method = dict(facts["method_checklist"])
    # The combined code/data/weights item cannot prove either specific fact.
    for key in METHOD[:-1]:
        if method[key].get("present") or key not in grounded or verdicts.get(key) != "yes":
            continue
        decided_by = audit.get("items", {}).get(key, {}).get("decided_by", "jev")
        source = "review" if decided_by == "llm" else "jev"
        if observation := _observe(spans, quotes.get(key) or "", source=source):
            method[key] = dict(present=True, **observation)
    return dict(facts, method_checklist=method)


def with_questions(facts: dict) -> dict:
    """Add the criterion to the response, including evidence already in the cache."""
    method = facts.get("method_checklist", {})
    questions = {key: dict(fact, asked=criterion_question(key)) for key, fact in method.items()
                 if key in METHOD[:-1] and fact.get("source") in {"jev", "review"} and "asked" not in fact}
    return dict(facts, method_checklist={**method, **questions}) if questions else facts
