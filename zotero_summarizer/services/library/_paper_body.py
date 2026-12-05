"""One cleaned paper body for every stage that judges the paper (#136).

Owner: the LLM stages read the WHOLE paper with only the reference list (and boilerplate)
removed. ``extract_body`` extracts once (the review's injected extractor, the one the digest,
verifier and receipt already bind; the fitz parser only supplies section layout) and ``clean``
strips only what is not the paper's argument: reference lists, acknowledgements / funding /
conflict / licence boilerplate and running headers + page numbers. Appendices stay.
``text_cap`` is the character window the body must fit; only above it do digest and
rubric fall back to selection / map_reduce, visibly (``long_paper_note``).
"""
from __future__ import annotations

import logging
import re
from collections import Counter
from pathlib import Path
from typing import Any, NamedTuple

from zotero_summarizer.integrations._pdf_table_rows import rejoin_pdf_rows

LOGGER = logging.getLogger(__name__)

# pdftotext prose is ~2.5-3 chars/token; 3 keeps the window conservative on the real text.
_CHARS_PER_TOKEN = 3
# Instructions, goals, claims, repair/retry suffixes sharing the window with the body.
_PROMPT_RESERVE_TOKENS = 12_000

_REF_HEADING = re.compile(
    r"^[ \t]*(?:\d+\.?[ \t]*)?(?:references(?: and notes)?|bibliography)[ \t]*$", re.I | re.M)
_SINGULAR_REF = re.compile(r"(?:\d+\.?\s+)?reference", re.I)
_REF_NUMBER = re.compile(r"^\s*(?:\[(\d+)\]|(\d+)\.(?=\s|$)|(\d+)\s+(?=[A-Z])|(\d{1,3})$)")
_SURNAME_FIRST = re.compile(r"^[^\W\d_][^,.;:]{0,40},\s+[A-Z]\.")
_AUTHOR = re.compile(r"^(?:[A-Z]\.\s*(?:[A-Z]\.\s*)*[^\W\d_]|[^\W\d_][^.;:\d]{0,90}(?:,|\bet al\.))")
_PUBLICATION = re.compile(
    r"\b(?:arXiv|doi|Proceedings|Journal|Conference|Press)\b|\bpp?\.\s*\d"
    r"|\b(?:19|20)\d{2}(?: [A-Z][a-z]{2})?;\s*\d+(?:\(\d+\))?:\s*\w", re.I)
_NAME = r"[^\W\d_][\w'’\-]+"
_PROPER_NAME = r"[A-ZÀ-ÖØ-Þ][\w'’\-]+"
_ENTRY_AUTHOR = re.compile(
    rf"^(?:{_NAME}(?:\s+{_NAME}){{0,3}},\s*(?:[A-Z]\.|[A-Z]{{1,3}}\b|{_PROPER_NAME}(?:[.,]|\s+et al\.))"
    rf"|(?:[A-Z]\.\s*)+{_NAME}\s*[,.;]"
    rf"|{_NAME}(?:\s+{_NAME}){{0,3}}\s+[A-Z]{{1,3}}[.,]\s"
    rf"|{_NAME}(?:\s+{_NAME}){{0,3}}\s+(?:et al\.|\((?:19|20)\d{{2}}[a-z]?\))"
    rf"|(?:{_PROPER_NAME}\s+){{1,4}}{_PROPER_NAME},\s+(?:{_PROPER_NAME}\s+){{1,4}}{_PROPER_NAME}[,.])"
)
_ENTRY_PUBLICATION = re.compile(
    r"\b(?:19|20)\d{2}[a-z]?\b|\barXiv\s*:\s*\d|\bdoi\s*:\s*10\.|"
    r"\bpp?\.\s*\d|\bvol\.\s*\d|https?://\S+", re.I)
_ENTRY_TAIL = re.compile(
    r"^(?:\(?(?:19|20)\d{2}\s*[:),.;]|arXiv\s*:?\s*\d|doi\s*:|https?://|vol\.|pp?\.|\d+[–-]\d+)", re.I)
_DATED_RECORD = re.compile(r"\.\s+(?:19|20)\d{2}\.\s+[\w]|\b(?:19|20)\d{2}\.\s+URL\s+https?://")
_SECTION_HEADING = re.compile(
    r"(?:\d+(?:\.\d+)*\.?\s+)?(?:abstract|introduction|background|related work|"
    r"methods?|methodology|materials and methods|experimental setup|experiments|evaluation|"
    r"results|discussion|conclusions?|limitations|future work|results and discussion|"
    r"conclusions? and future work|data availability|code availability)", re.I)
_LONG_AUTHOR_LIST = re.compile(r"^(?:[A-Z][^,.\n]{2,40}, ){3}")
_BOILERPLATE_HEADING = re.compile(
    r"^[ \t]*(?:\d+\.?[ \t]*)?(?:acknowledg(?:e)?ments?|funding|conflicts? of interests?|competing interests?|"
    r"declaration of (?:competing )?interests?|disclosure statements?)[ \t]*$", re.I | re.M)
_LICENCE_LINE = re.compile(
    r"^[ \t]*(?:©|copyright\b|licensed under\b|this work is licensed\b|creative commons\b|"
    r"permission to make digital\b)", re.I)
_APPENDIX_HEADING = re.compile(r"^[ \t]*(?:\d+(?:\.\d+)*\.?\s+)?(?:appendix|appendices|supplementary|supplemental)\b", re.I)
_APPENDIX_LABEL = re.compile(r"^\s*[A-Z](?:\.\d+)*\.?\s+(?=[A-Z])")
_APPENDIX_SUBSECTION = re.compile(r"^[A-Z](?:\.\d+)+\.?\s+(?=[A-Z])")
_LONE_LETTER = re.compile(r"^[ \t]*[A-Z][ \t]*$")
_CITATION = re.compile(
    r"\b(?:19|20)\d\d\b|arXiv|doi|https?://|\bpp?\.|et al\.|Proceedings|Journal|Conference|Press\b", re.I)
_PAGE_NUMBER = re.compile(r"^[ \t]*\d{1,3}[ \t]*$")
_REF_WINDOW = 12            # consecutive non-empty lines without a citation cue end a reference list
_BOILERPLATE_CAP = 1_500    # a boilerplate block never eats more than this


def _reference_lines(text: str) -> tuple[list[int], list[str]]:
    offsets, lines = [], []
    pos = 0
    for line in text.split("\n"):
        if line.strip():
            offsets.append(pos)
            lines.append(line.strip())
        pos += len(line) + 1
    return offsets, lines


def _citation_entry(text: str) -> bool:
    """A bibliographic prefix and a publication marker, not a bare URL or year."""
    text = text.lstrip('\u200b ')
    return bool(_ENTRY_AUTHOR.match(text) and _ENTRY_PUBLICATION.search(text))


def _numbered_entries(lines: list[str], citations: list[bool], sections: set[int]) -> dict[int, int]:
    """Bridge wraps inside a confirmed list, never across a section boundary."""
    anchors = [(i, int(next(x for x in m.groups() if x is not None)))
               for i, line in enumerate(lines) if (m := _REF_NUMBER.match(line)) and
               (not m[4] or (i + 1 < len(lines) and _SURNAME_FIRST.match(lines[i + 1])))]
    links = {}
    for (i, num), (j, after) in zip(anchors, anchors[1:]):
        if after != num + 1 or any(k in sections for k in range(i, j + 1)):
            continue
        if any(citations[i:j]) and len(" ".join(lines[i:j]).split()) <= 110:
            links[i] = j
    return links


def _entry_end(lines: list[str], start: int, *, stop: int, sections: set[int]) -> int:
    """Consume only a corroborated entry prefix, not its uncertain trailing lines."""
    entry = _REF_NUMBER.sub('', lines[start], count=1).lstrip('\u200b ')
    for i in range(start, min(stop, start + _REF_WINDOW)):
        if i != start:
            if i in sections:
                break
            entry = (entry + ' ' + lines[i]).strip()
        if _citation_entry(entry):
            end = i + 1
            while end < stop and end not in sections and _ENTRY_TAIL.match(lines[end]):
                end += 1
            return end
    return start


def _headingless_end(lines: list[str], start: int, links: dict[int, int], sections: set[int]) -> int:
    second = links.get(start)
    if second not in links:
        return start  # require two entries and a third consecutive anchor
    if _entry_end(lines, start, stop=second, sections=sections) == start:
        return start
    index, end = second, start
    while index < len(lines) and index not in sections:
        # Two confirmed neighbouring entries can enclose wrapped text. At the
        # end of the run only the corroborated prefix/metadata of the last entry counts.
        following = links.get(index, len(lines))
        entry_end = _entry_end(lines, index, stop=following, sections=sections)
        if entry_end == index:
            break
        end = entry_end
        index = following
    return end


def _section_title(line: str) -> bool:
    """An appendix label and title, not a wrapped author initial or running prose."""
    return (2 <= len(line.split()) <= 14 and not any(mark in line for mark in '.,;”"')
            and not _CITATION.search(line))


def _named_appendix(line: str) -> bool:
    if _APPENDIX_HEADING.match(line):
        return len(line.split()) <= 2 or _section_title(line)
    label = _APPENDIX_SUBSECTION.match(line)
    return bool(label and _section_title(line[label.end():]))


def _appendix_at(lines: list[str], i: int, links: dict[int, int]) -> bool:
    if _named_appendix(lines[i]):
        return True
    if i + 1 in links or i + 2 in links:  # an initial inside a numbered bibliography entry
        return False
    label = _APPENDIX_LABEL.match(lines[i])
    if label:
        return _section_title(lines[i][label.end():])
    return bool(_LONE_LETTER.fullmatch(lines[i]) and i + 1 < len(lines) and
                lines[i + 1][0].isupper() and _section_title(lines[i + 1]))


def _reference_end(lines: list[str], start: int, cues: list[bool], links: dict[int, int], sections: set[int]) -> int:
    i = start
    while i < len(lines):
        if i in sections or _appendix_at(lines, i, links):
            break
        if i in links:
            i = links[i]
        elif any(cues[i:i + _REF_WINDOW]):
            i += 1
        elif _LONG_AUTHOR_LIST.match(lines[i]):
            # Follow an author list, not an arbitrary number of long citation-free lines.
            end = i + 1
            while end < len(lines) and _LONG_AUTHOR_LIST.match(lines[end]):
                end += 1
            if not any(cues[end:end + _REF_WINDOW]):
                break
            i = end
        else:
            break
    return i


def _headed_list(lines: list[str], start: int, cues: list[bool], sections: set[int]) -> bool:
    end = next((i for i in range(start, min(start + _REF_WINDOW, len(lines))) if i in sections), start + _REF_WINDOW)
    if sum(cues[start:end]) < 2:
        return False
    excerpt = lines[start:end]
    return bool(_DATED_RECORD.search(' '.join(excerpt)) or any(
        _PUBLICATION.search(line) or _AUTHOR.match(line) or _LONG_AUTHOR_LIST.match(line) for line in excerpt
    ))


def _wrapped_title_at(lines: list[str], start: int, sections: set[int]) -> int | None:
    """Recognize a heading word inside the first, word-wrapped citation."""
    if start >= len(lines) or not lines[start].endswith(','):
        return None
    limit = min(start + _REF_WINDOW, len(lines))
    i = start + 1
    while i < limit and re.fullmatch(r"[A-Z]\.", lines[i]):
        i += 1
    if not (start + 1 < i < limit - 1 and _SECTION_HEADING.fullmatch(lines[i])
            and lines[i].isalpha() and lines[i + 1][0].islower()
            and _SURNAME_FIRST.match(' '.join(lines[start:i]))):
        return None
    end = next((j for j in range(i + 1, limit) if j in sections), limit)
    return i if _citation_entry(' '.join(lines[start:end])) else None


def _strip_references(text: str) -> tuple[str, int]:
    """Confirm each list with citations, not its position in the paper; keep subsequent sections."""
    offsets, lines = _reference_lines(text)
    offsets.append(len(text))
    sections = {i for i, line in enumerate(lines) if _SECTION_HEADING.fullmatch(line)
                or _REF_HEADING.fullmatch(line) or _BOILERPLATE_HEADING.fullmatch(line) or _named_appendix(line)}
    citations = [bool(_CITATION.search(line)) for line in lines]
    links = _numbered_entries(lines, citations, sections)
    # Years and URLs can continue a confirmed bibliography, but don't establish one.
    cues = [citation or line.startswith('[') and bool(_REF_NUMBER.match(line))
            for citation, line in zip(citations, lines)]
    blocks = []
    i = 0
    while i < len(lines):
        headed = bool(_REF_HEADING.fullmatch(lines[i]))
        singular = bool(_SINGULAR_REF.fullmatch(lines[i]))
        start = i + int(headed or singular)
        end = _headingless_end(lines, start, links, sections)
        # “Reference” also labels data-table columns. Only a numbered run can
        # disambiguate that spelling; a recognized heading can license unnumbered entries.
        boundaries = sections
        if headed and (wrapped_title := _wrapped_title_at(lines, start, sections)) is not None:
            boundaries = sections - {wrapped_title}
        if (headed and _headed_list(lines, start, cues, boundaries)) or (singular and end > start):
            end = _reference_end(lines, start, cues, links, boundaries)
        if end > start:
            blocks.append((offsets[i], offsets[end]))
            i = end
            continue
        i += 1
    removed = 0
    for start, end in reversed(blocks):
        text = text[:start].rstrip("\n") + "\n\n" + text[end:].lstrip("\n")
        removed += end - start
    return text, removed


def _boilerplate_end(text: str, start: int) -> int:
    """End of the boilerplate block whose heading line starts at ``start``: first blank line,
    reference/appendix heading or short heading-like line after a sentence end (capped)."""
    lines = text[start:start + _BOILERPLATE_CAP + 400].split("\n")
    pos = len(lines[0]) + 1
    for k in range(1, len(lines)):
        line, prev = lines[k], lines[k - 1]
        heading_like = (len(line) < 70 and line.strip() and line.strip()[0].isalnum() and not line.rstrip().endswith((".", ",", ";"))
                        and prev.rstrip().endswith("."))
        if (not line.strip() or _REF_HEADING.match(line) or _APPENDIX_HEADING.match(line) or heading_like
                or pos > _BOILERPLATE_CAP):
            break
        pos += len(line) + 1
    return start + pos


def _strip_boilerplate(text: str) -> tuple[str, int]:
    removed = 0
    while (m := _BOILERPLATE_HEADING.search(text)) is not None:
        end = _boilerplate_end(text, m.start())
        text, removed = text[:m.start()] + text[end:], removed + end - m.start()
    lines, kept = text.split("\n"), []
    skip = 0
    for line in lines:
        if skip or _LICENCE_LINE.match(line):
            removed += len(line) + 1
            skip = 0 if line.rstrip().endswith(".") else (skip or 3) - 1
            continue
        kept.append(line)
    return "\n".join(kept), removed


def _strip_running_headers(text: str) -> tuple[str, int]:
    """Drop lines repeated >=4 times that only ever stand at a page edge, and bare page numbers
    at a page edge (pages are joined by a blank line)."""
    pages = text.split("\n\n")
    edge = Counter()
    for page in pages:
        lines = [x for x in page.split("\n") if x.strip()]
        for line in {lines[0].strip(), lines[-1].strip()} if lines else ():
            edge[line] += 1
    total = Counter(x.strip() for x in text.split("\n") if x.strip())
    headers = {line for line, n in edge.items()
               if n >= 4 and total[line] == n and 12 <= len(line) <= 120 and not line.endswith(".")}
    removed, out = 0, []
    for page in pages:
        lines = page.split("\n")
        idx = [i for i, x in enumerate(lines) if x.strip()]
        drop = set()
        for i in (idx[:1] + idx[-1:]):
            if lines[i].strip() in headers or (_PAGE_NUMBER.match(lines[i]) and len(idx) > 1):
                drop.add(i)
        removed += sum(len(lines[i]) + 1 for i in drop)
        out.append("\n".join(x for i, x in enumerate(lines) if i not in drop))
    return "\n\n".join(out), removed


def _tidy(text: str) -> str:
    text = text.replace("\x0c", "\n").replace("\u00ad", "")
    text = re.sub(r"-\n(?=[a-z])", "", text)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def clean_views(raw: str) -> tuple[str, str, dict[str, int]]:
    """Return the review body and reference-free text that retains disclosures."""
    text, headers = _strip_running_headers(_tidy(raw))
    reference_free, references = _strip_references(text)
    text, boilerplate = _strip_boilerplate(reference_free)
    body = _tidy(text)
    return body, reference_free, {"extracted": len(raw), "body": len(body), "removed": len(raw) - len(body),
                                  "references": references, "boilerplate": boilerplate, "headers": headers}


def clean(raw: str) -> tuple[str, dict[str, int]]:
    """``(body, stats)``: hyphen/whitespace cleanup, then references, boilerplate, headers out."""
    body, _, stats = clean_views(raw)
    return body, stats


def extract_body(extractor: Any, pdf_path: str | Path) -> tuple[str, dict[str, int]]:
    """``(body, stats)`` from the review's one extractor; logs extracted - removed chars."""
    raw = extractor.extract_text(pdf_path)
    body, stats = clean(raw)
    body = rejoin_pdf_rows(body, pdf_path)
    stats.update(body=len(body), removed=len(raw) - len(body))
    LOGGER.info("paper body %s: %d chars extracted - %d removed (refs %d, boilerplate %d, headers %d) = %d",
                Path(pdf_path).name, stats["extracted"], stats["removed"], stats["references"],
                stats["boilerplate"], stats["headers"], stats["body"])
    return body, stats


class TextCap(NamedTuple):
    chars: int   # characters of body each stage may read
    whole: bool  # True: the whole body is the contract; above ``chars`` the digest maps-reduces


def text_cap(qr: Any, provider: Any, *, lean_tier: bool) -> TextCap:
    """Use one token budget for lean and whole-body review, with legacy fallbacks."""
    default_cap = int(qr.lean_max_text_chars if lean_tier else qr.max_text_chars)
    window = (getattr(provider, "num_ctx", None) if lean_tier
              else getattr(provider, "deep_review_context_window_tokens", None))
    if window is None and (lean_tier or getattr(provider, "is_local", False)):
        return TextCap(default_cap, False)
    output = int(getattr(provider, "max_tokens", 0) or 0)
    tokens = int(window if window is not None else qr.context_window_tokens) - _PROMPT_RESERVE_TOKENS - output
    chars = tokens * _CHARS_PER_TOKEN
    if window is not None and tokens <= 0:
        if lean_tier:
            raise ValueError("Lean review context must leave room for paper text after prompt and output reserves")
        raise ValueError("Deep-review context window leaves no room for source text")
    if lean_tier:
        return TextCap(min(default_cap, chars), False)
    return TextCap(chars if window is not None else max(default_cap, chars), True)


def long_paper_note(chars: int, cap: int, chunk_chars: int) -> str:
    """Visible note when the body exceeds the window (empty otherwise)."""
    if chars <= cap:
        return ""
    parts = -(-chars // max(1, chunk_chars - 200))
    return f"Long paper: read in {parts} parts ({chars:,} chars exceed the {cap:,}-char window)."


def read_body(extractor: Any, pdf_path: str | Path, config: Any, lean_tier: bool) -> tuple[str, dict[str, Any]]:
    """``(body, window)`` for one review: the cleaned body plus its stats, the per-stage char cap
    (the deep-review provider's ``text_cap``) and the visible long-paper note."""
    from zotero_summarizer.models.providers import resolve_stage

    qr = config.quality_review
    body, stats = extract_body(extractor, pdf_path)
    cap = text_cap(qr, resolve_stage(config.llm_routing, "deep_review").provider, lean_tier=lean_tier)
    chars, whole = cap.chars, cap.whole
    note = long_paper_note(len(body), chars, qr.map_chunk_chars) if whole else ""
    if not whole and len(body) > chars:
        note = f"Partial read: the {len(body):,}-char body exceeds the {chars:,}-char window."
    if note:
        LOGGER.info("%s", note)
    return body, {**stats, "cap": chars, "whole_body": whole, "note": note}
