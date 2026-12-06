"""Recover confirmed PDF table rows without replacing or reordering source words."""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path


_DECIMAL = re.compile(r"(?<![\w.])\d+\.\d+%?(?![\w.])")
_NUMERIC_CHARS = re.compile(r"[\d.%\s,()±+-]")


def _layout_rows(path: str | Path) -> dict[str, set[tuple[str, ...]]]:
    import fitz

    rows = defaultdict(set)
    try:
        with fitz.open(path) as document:
            for page in document:
                for line in page.get_text(sort=True).splitlines():
                    if len(_DECIMAL.findall(line)) >= 3 and len(_NUMERIC_CHARS.sub('', line)) < len(line) / 2:
                        words = tuple(line.split())
                        rows[words[0]].add(words)
    except (fitz.FileDataError, fitz.FileNotFoundError):
        return {}  # Optional corroboration; the primary extractor already supplied the source text.
    return rows


def _match_row(words: list[tuple[str, ...]], start: int, row: tuple[str, ...]) -> int:
    """Match consecutive whole lines; never cross a blank line or PDF page break."""
    n = 0
    for end in range(start, len(words)):
        part = words[end]
        if not part or part != row[n:n + len(part)]:
            break
        n += len(part)
        if n == len(row):
            return end + 1
    return start


def rejoin_pdf_rows(text: str, pdf_path: str | Path) -> str:
    """Use page geometry only when exactly one complete row matches extracted words in order."""
    if len(_DECIMAL.findall(text)) < 3:
        return text
    rows = _layout_rows(pdf_path)
    if not rows:
        return text
    lines = text.split('\n')
    words = [tuple(line.split()) for line in lines]
    result = []
    start = 0
    while start < len(lines):
        candidates = rows.get(words[start][0], ()) if words[start] else ()
        ends = {_match_row(words, start, row) for row in candidates} - {start}
        end = next(iter(ends)) if len(ends) == 1 else start + 1
        result.append(' '.join(line.strip() for line in lines[start:end]) if end > start + 1 else lines[start])
        start = end
    return '\n'.join(result)
