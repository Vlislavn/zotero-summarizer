"""Is the fetched source text a paper at all? (bot-wall / interstitial / paywall stub guard)

A Cloudflare «Performing security verification» page, an «Access Denied» error or a
paywall stub is not the article; a scientific grade, writing-friction label or concern
list derived from it is a fabricated verdict about a paper nobody read. Two deterministic
detectors, no model call:

- ``unreadable_source(text, title)``: new reviews, on the cleaned body BEFORE any LLM stage.
- ``unreadable_review(entry)``: stored reviews, at projection time. A stored review keeps no
  source text, so it reads the model's own wording about the text (narrow patterns, and only
  when the retained body length is absent or short).

Both return a short reason (the matched phrase) or ``None``. A short body alone never counts.
"""
from __future__ import annotations

import re
from typing import Any

from zotero_summarizer.integrations._interstitial import SHORT_SOURCE_CHARS, unreadable_source as unreadable_source

# The model's own wording about an unreadable source (stored reviews). Narrow on purpose:
# a bare «interstitial» is lung disease, a bare «Cloudflare» may be the topic.
_WORDING = re.compile(
    r"bot[- ]?(?:verification|wall|check)|security[- ]verification|"
    r"(?:verification|challenge|cloudflare|bot)[^.]{0,30}interstitial|interstitial (?:page|notice)|"
    r"cloudflare[^.]{0,40}(?:verification|challenge|notice|block)|just a moment|"
    r"(?:access denied|captcha|paywall)[^.]{0,20}(?:page|notice|stub)|"
    r"(?:text|content|page|body)[^.]{0,30}(?:inaccessible|not accessible)|no paper content", re.I)
_ABOUT_SOURCE = re.compile(r"suppl|provid|retriev|fetch|source|text", re.I)


def _model_words(entry: dict[str, Any]) -> list[str]:
    digest = entry.get("model_digest") or entry.get("digest") or {}
    fields = [digest.get(k) for k in ("verdict", "read_why", "tldr", "key_weakness")]
    fields += list(digest.get("writing_reasons") or [])
    fields += list((entry.get("quality") or {}).get("red_flags") or [])
    return [str(f) for f in fields if f]


def unreadable_review(entry: dict[str, Any]) -> str | None:
    """Reason a STORED review rests on an unreadable source, else ``None``."""
    if entry.get("source_unreadable"):
        return str(entry["source_unreadable"])
    body = (entry.get("text_window") or {}).get("body")
    if isinstance(body, int) and body >= SHORT_SOURCE_CHARS:
        return None  # a real body was read; the model's words are about something else
    for words in _model_words(entry):
        found = _WORDING.search(words)
        if found and _ABOUT_SOURCE.search(words):
            return f"stored review says the source was not the paper (matched {found.group(0)!r})"
    return None


def withheld_digest(digest: dict[str, Any], reason: str) -> dict[str, Any]:
    """The digest view without scientific verdict fields: no grade, writing friction or
    reasons, no read decision; the read note says the source was not readable (retry)."""
    return {**digest, "grade": "", "writing_friction": None, "writing_reasons": [], "read_decision": "",
            "read_why": f"Source text not readable ({reason}); retry the review once the full text is available."}
