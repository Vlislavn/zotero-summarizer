"""Allowlisted features from review responses; no raw output or exception messages."""
from __future__ import annotations

from collections import Counter, deque
from statistics import median
from threading import Lock
from typing import Any
from unicodedata import category

from zotero_summarizer import model_journal
from zotero_summarizer.models import PaperDigest
from zotero_summarizer.services.library import _paper_type_checklists as pc
from zotero_summarizer.services.library import _quality_prompts as qp

_CRITERIA = {item.key for spec in pc.CHECKLISTS.values() for item in spec.items}
_TYPES = {ptype.value for ptype in pc.PaperType}
_STAGES = {"generator": "digest", "generator_parse_retry": "digest", "correction": "correction",
           "verifier": "verifier", "paper_type": "paper_type", "goals": "goals", "card_tldr": "card_tldr"}
_QUALITY = {
    "RubricLLMResponse": ("quality_rubric", qp.QUALITY_RUBRIC_PROMPT),
    "SelfVerifyResponse": ("quality_verify", qp.SELF_VERIFY_PROMPT),
    "OverstatementLLMResponse": ("overstatement", qp.OVERSTATEMENT_PROMPT),
}


def _enum(value: Any, allowed: set[str]) -> str | None:
    return value if isinstance(value, str) and value in allowed else None


def _map(value: Any) -> dict:
    if hasattr(value, "model_dump"):
        return value.model_dump()
    return value if isinstance(value, dict) else {}


def digest_fields(value: dict) -> dict:
    params = value.get("parameters")
    parameters = None
    if isinstance(params, dict):
        parameters = {name: model_journal.safe_excerpt(params.get(name), limit=120)
                      for name in ("dataset", "sample_size", "architecture")}
        for name in ("baselines", "metrics"):
            entries = params.get(name)
            parameters[name] = [model_journal.safe_excerpt(item, limit=120) for item in entries[:16]] if isinstance(entries, list) else []
        flag = params.get("external_validation")
        parameters["external_validation"] = flag if isinstance(flag, bool) else None
    return dict(read_decision=_enum(value.get("read_decision"), {"read", "skim", "skip"}),
                basis=_enum(value.get("basis"), {"full_text", "abstract", "map_reduce"}), parameters=parameters)


def _checks(value: dict, key: str, allowed: set[str]) -> dict:
    return {name: _enum(str(verdict).strip().lower(), allowed) or "abstain"
            for name, verdict in _map(value.get(key)).items() if name in _CRITERIA}


def claim_verdicts(raw: Any) -> list[dict]:
    checks = _map(raw).get("checks")
    if not isinstance(checks, list):
        return []
    result = []
    for check in checks[:512]:
        row = _map(check)
        idx, supported, evidence = row.get("index"), row.get("supported"), row.get("evidence")
        if type(idx) is int and isinstance(supported, bool):
            result.append(dict(index=idx, supported=supported, evidence_indices=[i for i in evidence[:8] if type(i) is int]
                               if isinstance(evidence, list) else []))
    return result


def verified_claim_features(claims: list[str], parsed: Any, *, rejected: bool) -> dict:
    checks = claim_verdicts(parsed)
    for row in checks:
        claim = claims[row['index']]
        row['claim_sha256'] = model_journal.sha256(claim)
        row['field'] = model_journal.safe_identifier(claim.partition(':')[0].split('[', 1)[0])
    return dict(status='rejected' if rejected else 'accepted',
                reason='unsupported_claim' if rejected else None, claims=checks, claim_count=len(claims))


def _goal_rows(value: dict) -> list[dict]:
    facets = value.get("summaries", [value])
    if not isinstance(facets, list):
        return []
    return [dict(index=row.get("goal_index") if type(row.get("goal_index")) is int else None,
                 relevant=row.get("relevant") if isinstance(row.get("relevant"), bool) else None,
                 quote_count=len(row["supporting_quotes"]) if isinstance(row.get("supporting_quotes"), list) else None)
            for facet in facets[:64] if (row := _map(facet))]


def _decision(stage: str, raw: Any) -> dict:
    value = _map(raw)
    if not value:
        return dict(status="abstain", reason="no_structured_response")
    if stage in {"digest", "correction"}:
        features = digest_fields(value)
        if stage == "correction":
            features["fields_returned"] = sorted(set(value) & PaperDigest.model_fields.keys())
    elif stage == "verifier":
        checks = claim_verdicts(value)
        return dict(status="rejected" if any(not c["supported"] for c in checks) else "ok",
                    reason="unsupported_claim" if any(not c["supported"] for c in checks) else None, claims=checks)
    elif stage == "quality_rubric":
        features = {"items": _checks(value, "checks", {"yes", "no", "na"})}
    elif stage == "quality_verify":
        features = {"items": _checks(value, "verdicts", {"confirm", "reject"})}
    elif stage == "paper_type":
        confidence = value.get("confidence")
        features = dict(type=_enum(value.get("paper_type"), _TYPES), secondary=_enum(value.get("secondary"), _TYPES),
                        confidence=confidence if isinstance(confidence, (int, float)) and 0 <= confidence <= 1 else None)
    elif stage == "goals":
        features = {"goals": _goal_rows(value)}
    elif stage == "overstatement":
        items = value.get("overstatements")
        features = {"flag_count": len(items) if isinstance(items, list) else None}
    else:
        features = {"labels": [label for item in (value.get("bullets") or [])[:3]
                               if (label := _enum(_map(item).get("label"), {"New", "Take", "Caveat"}))]}
    return dict(status="ok", **features)


_OUTPUT_LOCK = Lock()
_OUTPUT_SAMPLES: dict[str, deque[int]] = {}


def _output_anomaly(stage: str, client: Any, usage: dict, completion: dict) -> dict:
    tokens = usage.get('completion_tokens')
    if tokens is None or tokens <= 0:
        return {}
    with _OUTPUT_LOCK:
        samples = _OUTPUT_SAMPLES.setdefault(stage, deque(maxlen=50))
        typical = median(samples) if len(samples) >= 5 else None
        samples.append(tokens)
    cap = getattr(client, 'max_tokens', None)
    over_cap = type(cap) is int and cap > 0 and tokens > cap
    over_median = typical is not None and tokens >= 7 * typical
    if not (over_cap or over_median):
        return {}
    text = completion.get('text')
    return {'output_anomaly': {
        'max_tokens': cap, 'stage_median_tokens': typical,
        'over_max_tokens': over_cap, 'at_least_7x_median': over_median,
        'reasoning_tokens': usage.get('reasoning_tokens'),
        'visible_characters': len(text) if text is not None else None,
        'visible_newlines': text.count('\n') if text is not None else None,
        'char_classes': dict(Counter(category(char)[0] for char in text)) if text is not None else None,
    }}


def record_call(paper: model_journal.Paper | None, phase: str, client: Any, **result: Any) -> None:
    if paper is None:
        return
    schema = result.get("schema")
    stage, default_template = _QUALITY.get(getattr(schema, "__name__", None), (_STAGES.get(phase), phase))
    if stage is None:
        return

    def project() -> dict:
        provider, model, local = getattr(client, "journal_route", (None, None, False))
        completion, usage, error = result["completion"], result["usage"], result.get("error")
        decision = (dict(status="error", reason=type(error).__name__) if error is not None
                    else _decision(stage, result.get("value")))
        return dict(kind="model", phase=phase, attempt_id=result.get("attempt_id"),
                    provider=model_journal.safe_identifier(provider), model=model_journal.safe_identifier(model),
                    model_version=model_journal.safe_identifier(completion.get("model_version")),
                    prompt_schema_hash=model_journal.contract_hash(result.get("template") or default_template,
                                                                   schema.model_json_schema() if schema else None),
                    tokens_in=usage.get("prompt_tokens"), tokens_out=usage.get("completion_tokens"),
                    tokens_cached=usage.get("cached_tokens"), seconds=round(result["seconds"], 3),
                    usd_estimate=0.0 if local else None, finish_reason=completion.get("finish_reason"), decision=decision,
                    **_output_anomaly(stage, client, usage, completion))

    paper.emit(stage, project)
