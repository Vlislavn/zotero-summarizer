"""Recognize equal-valued named metric comparisons and look for local evidence of a tie."""
from __future__ import annotations

from decimal import Decimal
import re

from zotero_summarizer.services.library._digest_verification import _normalized_number

_VS = r'\s+(?:vs\.?|versus)\s+'
_CONTEXT = re.compile(r'\s+(?:on|in|for|at|across|with)\s+')
_NUMBER = r'[+\-−]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|[+\-−]?\.\d+'
_VALUE = rf'({_NUMBER})(?:\s*(%|percent)(?!\w))?'
_END_VALUE = r'(?![\w/%]|[.,]\d|\s*(?:percent\b|%|(?:to\b|[−–—/-])\s*[+\-−]?\d))'
_PAIR = re.compile(rf'{_VALUE}{_VS}{_VALUE}{_END_VALUE}')
_RESULT_VALUE = re.compile(rf'(?:\s*[:=|,]\s*|\s+(?:was\s+|is\s+)?){_VALUE}\s*\.?')
_CLAUSE = re.compile(r'[\r\n;]+|(?<=[.!?])(?<!\bvs\.)\s+', re.IGNORECASE)
_LOCAL_CHARS = 160  # one short result statement or table row, not a document-wide hit


def _normalize(text: str) -> str:
    return ' '.join(text.casefold().split())


def _value(number: str, unit: str | None) -> tuple[Decimal, bool]:
    return Decimal(_normalized_number(number.replace('−', '-'))), unit is not None


def _comparison(entry: str) -> tuple[str, str, str, str, tuple[Decimal, bool]] | None:
    head, _, tail = _normalize(entry).partition(':')
    names = re.split(_VS, head, maxsplit=1)
    pair = _PAIR.match(tail.lstrip())
    if len(names) != 2 or not names[0] or not pair:
        return None
    left, right = names
    right, *context = _CONTEXT.split(right, maxsplit=1)
    if not right or left == right or _value(*pair.groups()[:2]) != _value(*pair.groups()[2:]):
        return None
    # Prefer the metric named after the values over a benchmark in the heading.
    suffix = tail.lstrip()[pair.end():].strip(' .')
    trailing = _CONTEXT.split(' ' + suffix, maxsplit=1)[-1].strip()
    metric = trailing or (context[0] if context else '')
    setup = context[0] if context and trailing else ''
    return left, right, metric, setup, _value(*pair.groups()[:2])


def _phrase(text: str) -> re.Pattern[str]:
    return re.compile(rf'(?<!\w){re.escape(text)}(?!\w)')


def _row_value(row: str, system: str, competitor: str, metric: str, setup: str,
               value: tuple[Decimal, bool]) -> bool:
    # Match the entire leading row label, not Atlas inside Atlas Large.
    label = re.match(rf'^{re.escape(system)}(?:\s*[:|,]\s*|\s+){re.escape(metric)}(?!\w)', row)
    if label is None or _phrase(competitor).search(row[label.start() + len(system):]):
        return False
    rest = row[label.end():]
    if setup:
        context = rf'\s+(?:on|in|for|at|across|with)\s+{re.escape(setup)}'
        rest, count = re.subn(rf'^{context}(?=\s*[:=|,]|\s)|{context}(?=\.?$)', '', rest, count=1)
        if not count:
            return False
    if not (result := _RESULT_VALUE.fullmatch(rest)):
        return False  # a threshold, footnote or another column is not this result
    number, unit = result.groups()
    # As in numeric preflight, a source table may omit the percent marker.
    return _value(number, unit or None)[0] == value[0] and (value[1] or not unit)


def lacks_tie_evidence(entry: str, source_text: str) -> bool:
    """Only a recognized equal comparison can be suspect; unrelated nearby numbers do not clear it."""
    if not (comparison := _comparison(entry)):
        return False
    left, right, metric, setup, value = comparison
    found_a = found_b = False
    for clause in _CLAUSE.split(source_text):
        row = _normalize(clause)
        if len(row) > _LOCAL_CHARS:
            continue
        if _comparison(row) in (comparison, (right, left, metric, setup, value)):
            return False  # the source explicitly states both values in the same setup
        if metric:
            found_a = found_a or _row_value(row, left, right, metric, setup, value)
            found_b = found_b or _row_value(row, right, left, metric, setup, value)
            if found_a and found_b:
                return False
    return True
