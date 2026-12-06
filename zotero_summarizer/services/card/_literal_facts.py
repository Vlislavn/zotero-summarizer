"""Locate literal fact candidates, not judgments about the paper or a release."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator, Sequence
from typing import Literal, NamedTuple, TypedDict

from zotero_summarizer.services.card.evidence import _observe, _spans
from zotero_summarizer.services.library import _paper_body, source_text


class FactRecord(TypedDict):
    slot: str
    value: str | None
    kind: str | None
    source: Literal["rule"]
    quote: str | None
    page: int | None
    status: Literal["found", "not_found", "unreadable"]


class _Candidate(NamedTuple):
    quote: str
    value: str | None = None
    kind: str | None = None


_PROMPT_TEXT = re.compile(
    r"^[ \t]*(?:[a-z0-9][.\d]*[ \t]+)?(?:[\w-]+(?: [\w-]+){0,4} )?"
    r"(?:system prompt|worker prompt|prompt templates|hyperparameters and prompts|user prompt)"
    r"[ \t]*[:.]?[ \t]*\n[^\n]{16,}", re.I | re.M,
)
_PROMPT_ACCESS = re.compile(
    r"\b(?:our|all|the) (?:agent |system |evaluation )?prompts?\b[^.!?]{0,80}"
    r"\b(?:are|is) (?:available|provided|released) (?:at|in)\b",
    re.I,
)
_MODEL_SIZE = re.compile(
    r"\b(?:Qwen|Llama|Gemma|gpt-oss|nemotron|Mistral)[\w.:-]{0,36}(?:-|:)\d+(?:\.\d+)?[BM]\b"
    r"|\b\d+(?:\.\d+)?\s*(?:billion|million) (?:trainable )?parameters\b",
    re.I,
)
_LICENSE_STATEMENT = re.compile(
    r"\b(?:licensed under|available under|distributed under|released under) (?:an? |the )?"
    r"(MIT|Apache(?:-2\.0| License)?|BSD|AGPL-3\.0|Creative Commons(?: Attribution(?:[- ][A-Za-z]+)?(?: [1-4]\.0)?)?|"
    r"CC[- ]BY(?:[- ](?:NC|ND|SA)){0,2}(?: [1-4]\.0)?)\b",
    re.I,
)
_LICENSE_NOTICE = re.compile(
    r"^CC[- ]BY(?:[- ](?:NC|ND|SA)){0,2}\s+[1-4]\.0\s+International\s+licen[cs]e\b",
    re.I | re.M,
)
_INTERVAL = re.compile(
    r"\b(?:95|90|99)\s*%\s*(?:bootstrap |Wilson |exact )?(?:confidence intervals?|CIs?)\b"
    r"|\b(?:we report|reported as|error bars represent)\b[^.!?]{0,80}(?:standard deviation|standard error)\b",
    re.I,
)
_RUNS = re.compile(
    r"\b(?:\d+|two|three|four|five|ten)\s+(?:(?:fixed|independent|random) )?(?:runs|random seeds)\b"
    r"|\b(?:with|using|with a)\s+(?:fixed )?(?:random )?seed\s*(?:of\s+|values?\s+|=\s*)?\d+\b",
    re.I,
)
_LIMITATIONS = re.compile(
    r"^[ \t]*(?:[A-Z\d]+(?:\.\d+)*[.)]?[ \t]+)?(?:(?:Discussion and|Study|Threats to Validity and) )?"
    r"Limitations[ \t]*[.:]?[ \t]*$",
    re.I | re.M,
)
_PEOPLE = re.compile(
    r"\b(?:\d{1,3}(?:,\d{3})+|\d+|four|five|six) (?:blinded |pairwise preference |human )?"
    r"(?:participants|users|votes|annotators|evaluators|chemists|physicians)\b",
    re.I,
)
_NO_RUNS = re.compile(r"\b(?:prior work|will|plan to|if time permits)\b", re.I)
_NO_PEOPLE = re.compile(r"\b(?:would|hypothetical|proposed experiment|wish|love to see|will recruit|winners)\b", re.I)
_PLATFORM = re.compile(
    r"\b(?:project (?:page|site)|leaderboard|live demo|web (?:application|app)|online platform)\s*"
    r"(?:is (?:available|hosted) )?(?::|at)?\s*"
    r"((?:https?://)?[a-z0-9][a-z0-9.-]+\.(?:ai|app|com|org|io|edu|ms)(?![\w-]|\.[\w-])(?:/[^\s,;)]+)?)",
    re.I,
)


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text.replace("\x00", ""))


def _prompts(lines: str, flat: str) -> Iterator[_Candidate]:
    for match in _PROMPT_TEXT.finditer(lines):
        heading = match.group().split("\n", 1)[0].lower()
        kind = "template" if "prompt templates" in heading else "example" if "user prompt" in heading else "unknown"
        yield _Candidate(match.group(), kind=kind)
    for match in _PROMPT_ACCESS.finditer(flat):
        # An appendix pointer is not a public release. The access phrase and its
        # immediate continuation are evidence to inspect, not a release claim.
        kind = "released" if " released " in match.group().lower() else "unknown"
        yield _Candidate(flat[match.start():match.end() + 55].split(". ", 1)[0], kind=kind)


def _licenses(raw: str) -> Iterator[_Candidate]:
    for match in _LICENSE_STATEMENT.finditer(raw):
        yield _Candidate(match.group(), match[1])
    for match in _LICENSE_NOTICE.finditer(raw):
        yield _Candidate(match.group(), match.group())


def _matches(pattern: re.Pattern, text: str, *, exclude: re.Pattern | None = None,
             lookbehind: int = 0) -> Iterator[_Candidate]:
    for match in pattern.finditer(text):
        if exclude is None or not exclude.search(text[max(0, match.start() - lookbehind):match.start()]):
            yield _Candidate(match.group(), match.group().strip())


def _platforms(flat: str) -> Iterator[_Candidate]:
    for match in _PLATFORM.finditer(flat):
        url = match[1].rstrip(".")
        yield _Candidate(match.group().rstrip("."), url if "://" in url else f"https://{url}")


def _candidates(raw: str, lines: str, flat: str, code: dict) -> dict[str, Iterator[_Candidate]]:
    url = code.get("url")
    repo = [_Candidate(url, url)] if url and code.get("status") in {"own_live", "own_unverified"} else []
    return {
        "repo": iter(repo),
        "license": _licenses(raw),
        "model_sizes": _matches(_MODEL_SIZE, flat),
        "prompts": _prompts(lines, flat),
        "uncertainty": _matches(_INTERVAL, flat),
        "runs_seeds": _matches(_RUNS, flat, exclude=_NO_RUNS, lookbehind=65),
        "limitations_section": _matches(_LIMITATIONS, lines),
        "participants_votes": _matches(_PEOPLE, flat, exclude=_NO_PEOPLE, lookbehind=110),
        "platform": _platforms(flat),
    }


def _record(slot: str, candidates: Iterator[_Candidate], spans: list[tuple[str, dict]]) -> FactRecord:
    for candidate in candidates:
        quote = " ".join(candidate.quote.split())
        if candidate.value and len(quote) > 240:
            continue  # don't expose a literal value that the displayed quote cannot support
        quote = quote[:240].rstrip()
        if observation := _observe(spans, quote, source="rule"):
            return FactRecord(slot=slot, status="found", source="rule", quote=quote, page=observation["page"],
                              value=candidate.value, kind=candidate.kind)
    return _empty(slot, "not_found")


def _empty(slot: str, status: Literal["not_found", "unreadable"]) -> FactRecord:
    return FactRecord(slot=slot, status=status, source="rule", quote=None, page=None, value=None, kind=None)


def collect_literal_facts(raw: str, body: str, pages: Sequence[str], *, code: dict | None = None,
                          title: str = "") -> list[FactRecord]:
    """Use the cleaned review body, except for notices removed by cleaning (license).

    Emit a candidate only with a quote locatable on an extracted page. A checked
    miss is not evidence that the paper lacks the fact.
    """
    lines = re.sub(r"[^\S\n]+", " ", _normalize(body))
    candidates = _candidates(_normalize(raw), lines, " ".join(lines.split()), code or {})
    if not pages or not body.strip() or source_text.unreadable_source(body, title):
        return [_empty(slot, "unreadable") for slot in candidates]
    spans = _spans({"pages": [_normalize(_paper_body._tidy(page)) for page in pages]})
    return [_record(slot, matches, spans) for slot, matches in candidates.items()]
