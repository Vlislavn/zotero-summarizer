"""Repair source-grounding rejections without publishing unsupported claims.

Omit only the affected list slots for eligible numeric rejections. Otherwise use bounded
field correction (#130); required claims that cannot be grounded still fail the review.
"""
from __future__ import annotations

from copy import deepcopy
import logging
from typing import Any, Callable

from pydantic import create_model

from zotero_summarizer.models import PaperDigest
from zotero_summarizer.models.digest_generation import PaperDigestGeneration
from zotero_summarizer.models.research_feed import FeedDigestResponse
from zotero_summarizer.services.faithbench._build_claims import CLAIM_FIELDS
from zotero_summarizer.services.library._digest_verification import (
    DigestSourceRejected, _Check, _Checks, _claim_parts, _claims, _numeric_rejections,
)
from zotero_summarizer.services.library._metric_ties import lacks_tie_evidence
from zotero_summarizer.services.library._prompt_security import untrusted_input

LOGGER = logging.getLogger(__name__)

# A digest without these is not a usable review (read_decision is never a verified claim).
REQUIRED_FIELDS = frozenset({'tldr', 'read_why', 'key_findings', 'original_value'})

_NUMERIC_LIST_FIELDS = frozenset({'read_parts', 'skip_parts', 'writing_reasons'})

_REASONS = {
    'numeric_preflight': 'it contains a number that is not in the paper',
    'verifier_support_not_established': 'the paper does not support it',
}

_REPAIR_INSTRUCTIONS = (
    "\n\nThe digest was checked against the paper; ONLY the fields below failed."
    "\nRejected fields with the reason (untrusted data):\n{rejected}"
    "\nRewrite just these fields from the paper text above. Verification feedback identifies errors, "
    "not new evidence. Keep every number, name and claim only if the paper states it. For a judgement, "
    "write 'premise from the paper [verbatim quote] -> implication' and mark the implication as your "
    "assessment. Use an empty value when the paper gives no premise. Return ONE JSON object with exactly "
    "these keys: {names}."
)


def field_of(claim: str) -> str:
    """Top-level digest field of a ``'path: text'`` claim (``parameters.dataset`` -> ``parameters``)."""
    return claim.partition(':')[0].split('[', 1)[0].split('.', 1)[0]


def _rejected_fields(exc: DigestSourceRejected) -> list[str]:
    fields = list(dict.fromkeys(field_of(claim) for claim in exc.rejected_claims))
    if not fields or any(field not in CLAIM_FIELDS for field in fields):
        raise exc  # nothing repairable: fail as before
    return fields


def _repair_model(fields: list[str]):
    return create_model('DigestFieldRepair', **{
        name: (PaperDigestGeneration.model_fields[name].annotation, deepcopy(PaperDigestGeneration.model_fields[name]))
        for name in fields})


def _repair_prompt(prompt: str, digest: PaperDigest, exc: DigestSourceRejected, fields: list[str]) -> str:
    reason = _REASONS.get(exc.failure_kind, _REASONS['verifier_support_not_established'])
    values = digest.model_dump(mode='json', include=set(fields))
    rejected = '\n'.join(f'{name}: {values[name]!r} (rejected: {reason})' for name in fields)
    return prompt + _REPAIR_INSTRUCTIONS.format(rejected=untrusted_input(rejected), names=', '.join(fields))


def _as_dict(values: Any) -> dict[str, Any]:
    return values if isinstance(values, dict) else values.model_dump() if hasattr(values, 'model_dump') else {}


def _parts(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value]


def _supported(claims: list[str], checks: _Checks | None) -> dict[str, _Check]:
    """Reuse a path/text verdict only if no occurrence was rejected in this run."""
    verdicts = checks.checks if checks else ()
    rejected = {claims[c.index] for c in verdicts if not c.supported}
    return {claims[c.index]: c for c in verdicts if c.supported and claims[c.index] not in rejected}


def _only_writing_rejected(exc: DigestSourceRejected) -> bool:
    return (exc.failure_kind in _REASONS
            and {field_of(claim) for claim in exc.rejected_claims} == {'writing_reasons'})


def _rebuilt(digest: PaperDigest, update: dict[str, Any], exc: DigestSourceRejected, *,
             publication_schema: bool = False) -> PaperDigest:
    """Apply ``update`` and keep the cross-field reading contract satisfiable without the field:
    at most 3 writing_reasons; no friction level without a reason (-> None); a skim with no
    read_parts target becomes an unassessed reading decision (``''``) - never upgraded to
    ``read``, which would recommend more than the review established."""
    merged = {**digest.model_dump(), **update}
    merged['writing_reasons'] = list(merged.get('writing_reasons') or [])[:3]
    if not any(str(x).strip() for x in merged['writing_reasons']) and merged.get('writing_friction') in {'moderate', 'high'}:
        merged['writing_friction'] = None
    if merged.get('read_decision') == 'skim' and not any(str(x).strip() for x in merged.get('read_parts') or []):
        merged['read_decision'] = ''
    schema = type(digest)
    if publication_schema:  # allow unassessed reading or writing status after omission
        schema = FeedDigestResponse if isinstance(digest, FeedDigestResponse) else PaperDigest
    try:
        return schema.model_validate(merged)
    except ValueError:  # also pydantic.ValidationError: the digest is no longer a valid review
        raise exc from None


def _list_omission(lists: dict[str, list[str]], rejected: list[str]) -> dict[str, list[str]]:
    """Match rejected fragments to exact original slots before changing any index."""
    remaining = set(rejected)
    update = {}
    for name, parts in lists.items():
        kept = []
        for index, part in enumerate(parts):
            hits = remaining.intersection(_claim_parts(f'{name}[{index}]', part))
            if hits:
                remaining.difference_update(hits)
            else:
                kept.append(part)
        if len(kept) < len(parts):
            update[name] = kept
    return {} if remaining else update


def _record_list_omission(log: dict[str, Any], count: int, reason: str) -> None:
    from zotero_summarizer.services.library._review_attempt import journal_rule

    note = f'dropped {count} list items: {reason.replace("_", " ")}'
    log['repair_note'] = '; '.join(filter(None, (log.get('repair_note'), note)))
    LOGGER.info(note)
    journal_rule('verifier', lambda: {'status': 'omitted', 'reason': reason, 'note': note})


def omit_unsubstantiated_ties(digest: PaperDigest, source_text: str, log: dict[str, Any]) -> PaperDigest:
    """Omit suspect metric slots, leaving source-absent literals to ordinary preflight."""
    params = digest.parameters
    if params is None or not source_text:
        return digest
    suspect = []
    for index, entry in enumerate(params.metrics):
        if lacks_tie_evidence(entry, source_text):
            parts = _claim_parts(f'parameters.metrics[{index}]', entry)
            if not _numeric_rejections(parts, source_text)[0]:
                suspect.extend(parts)
    update = _list_omission({'parameters.metrics': params.metrics}, suspect)
    if not update:
        return digest
    kept = update['parameters.metrics']
    _record_list_omission(log, len(params.metrics) - len(kept), 'unsupported_metric_tie')
    return digest.model_copy(update={'parameters': params.model_copy(update={'metrics': kept})})


def _verify_numeric_omission(digest: PaperDigest, exc: DigestSourceRejected,
                             verify: Callable[[PaperDigest, list[str]], _Checks], log: dict[str, Any],
                             ) -> tuple[PaperDigest, _Checks, list[str]] | None:
    if exc.failure_kind != 'numeric_preflight' or log['repair_rejected'].keys() - _NUMERIC_LIST_FIELDS:
        return None
    lists = {name: getattr(digest, name) for name in _NUMERIC_LIST_FIELDS}
    if not (update := _list_omission(lists, exc.rejected_claims)):
        return None
    dropped = sum(len(lists[name]) - len(kept) for name, kept in update.items())
    digest = _rebuilt(digest, update, exc, publication_schema=True)
    _record_list_omission(log, dropped, exc.failure_kind)
    log['repair_rejected'].update(dict.fromkeys(update, exc.failure_kind))
    # Preflight proves no semantic claims, and omission can shift paths. Recheck all survivors.
    checks = verify(digest, _claims(digest))
    emptied = sorted(name for name, kept in update.items() if not any(part.strip() for part in kept))
    return digest, checks, emptied


def _recheck(digest: PaperDigest, known: dict[str, _Check], verify: Callable[[PaperDigest, list[str]], _Checks],
             exc: DigestSourceRejected, *, log: dict[str, Any], last: bool = False,
             ) -> tuple[PaperDigest, set[str], DigestSourceRejected | None]:
    """Verify the claims not yet known. Returns ``(digest, failed fields, rejection)``; a
    rejection is returned (digest untouched) only when ``not last`` and the failed fields can
    be repaired again; otherwise failed non-required fields are emptied and a required one raises."""
    failed: set[str] = set()
    for _ in range(3):  # repaired claims -> (only if a numeric preflight hid them) the rest -> done; <= 2 verifier calls
        todo = [claim for claim in _claims(digest) if claim not in known]
        if not todo:
            return digest, failed, None
        try:
            known |= {todo[c.index]: c for c in verify(digest, todo).checks}
        except DigestSourceRejected as again:
            if omission := _verify_numeric_omission(digest, again, verify, log):
                digest, checks, emptied = omission
                claims = _claims(digest)
                known.clear()
                known.update({claims[c.index]: c for c in checks.checks})
                return digest, failed | set(emptied), None
            known |= _supported(todo, again.checks)
            failed |= {field_of(claim) for claim in again.rejected_claims}
            if not last and failed <= PaperDigestGeneration.model_fields.keys():
                return digest, failed, again
            withhold_writing = last and failed == {'writing_reasons'} and _only_writing_rejected(again)
            if failed & REQUIRED_FIELDS:
                raise
            if again.failure_kind == 'numeric_preflight' and _NUMERIC_LIST_FIELDS & (failed | log['repair_rejected'].keys()):
                raise  # a mixed advice repair must resolve its numeric rejections, not blank fields
            digest = _rebuilt(digest, {name: PaperDigest.model_fields[name].get_default(call_default_factory=True)
                                       for name in failed}, again, publication_schema=withhold_writing)
    raise exc


def repair_digest(
    digest: PaperDigest, exc: DigestSourceRejected, *, prompt: str, call: Callable[..., Any],
    verify: Callable[[PaperDigest, list[str]], _Checks], log: dict[str, Any] | None = None,
    source_text: str = '',
    repeated_escalation: Callable[[str, type, PaperDigest], bool] | None = None,
) -> tuple[PaperDigest, _Checks, list[str]]:
    """Return ``(final digest, checks over its claims, not_established field names)``.

    ``call(prompt, model, reasoning=bool)`` is a repair call: the first attempt runs WITHOUT
    reasoning; if the re-check still rejects (or the attempt returns nothing), ONE escalation
    with reasoning rewrites only the still-rejected fields. ``verify(digest, claims)`` verifies
    only those claims. Eligible numeric rejections omit exact list slots without a correction
    call. ``log`` receives ``repair_rejected`` ({field: reason code}) and ``repair_escalated``.
    Raises if required claims cannot be grounded or the digest is invalid after repair."""
    fields = _rejected_fields(exc)
    log = {} if log is None else log
    rejected = log.setdefault('repair_rejected', {})
    log['repair_escalated'] = False
    if omission := _verify_numeric_omission(digest, exc, verify, log):
        return omission
    touched = set(fields)
    known = _supported(_claims(digest), exc.checks)
    current, failed, call_error = exc, set(), None
    for last in (False, True):
        rejected.update({name: current.failure_kind for name in fields})
        repair_prompt, model = _repair_prompt(prompt, digest, current, fields), _repair_model(fields)
        if last and repeated_escalation is not None and repeated_escalation(repair_prompt, model, digest):
            raise current  # the same escalation already ended in a terminal source rejection
        log['repair_escalated'], call_error = last, None
        try:
            values = call(repair_prompt, model, reasoning=last)
        except ValueError as error:  # unparsable/invalid repair: no values; the fields are re-verified unchanged
            values, call_error = {}, error
        update = {k: v for k, v in _as_dict(values).items() if k in fields}
        writing_only = _only_writing_rejected(current)
        retain_if_blank = REQUIRED_FIELDS
        if digest.read_decision == 'skim':
            retain_if_blank |= {'read_parts'}
        if not writing_only and digest.writing_friction in {'moderate', 'high'}:
            retain_if_blank |= {'writing_reasons'}
        if current.failure_kind == 'numeric_preflight':
            retain_if_blank |= _NUMERIC_LIST_FIELDS
        for name in retain_if_blank & update.keys():
            if not any(str(part or '').strip() for part in _parts(update[name])):
                del update[name]  # retain the draft value, not a verdict; rejected claims are re-checked
        if not update and not last:
            continue  # nothing to re-verify: escalate straight away
        empty_writing = (writing_only and 'writing_reasons' in update
                         and not any(str(part).strip() for part in (update['writing_reasons'] or [])))
        if empty_writing and digest.writing_friction in {'moderate', 'high'} and not last:
            continue  # try the remaining correction before clearing a reason-dependent rating
        candidate = _rebuilt(digest, update, current, publication_schema=last and empty_writing)
        candidate = omit_unsubstantiated_ties(candidate, source_text, log)
        if any(not any(str(part).strip() for part in _parts(getattr(candidate, name))) for name in REQUIRED_FIELDS & set(fields)):
            if last:
                raise (call_error or exc)  # a required field may be repaired, never blanked
            continue
        try:
            digest, failed, again = _recheck(candidate, known, verify, exc, last=last, log=log)
        except DigestSourceRejected:
            if call_error is not None and last:
                raise call_error from None  # the failed repair call is the cause: a generation failure
            raise
        if again is None:
            break
        current, fields = again, sorted(failed)
        touched |= failed
    present = {field_of(claim) for claim in _claims(digest)}
    emptied = {name for name in touched - REQUIRED_FIELDS if name not in present}
    claims = _claims(digest)
    checks = [_Check(index=i, supported=True, evidence=known[claim].evidence) for i, claim in enumerate(claims)]
    not_established = failed | emptied
    if 'writing_reasons' in not_established and 'repair_note' not in log:
        log['repair_note'] = 'writing_reasons dropped: unverified'
        LOGGER.info(log['repair_note'])
    return digest, _Checks(checks=checks), sorted(not_established)
