"""Text signatures shared by browser acquisition and source admission."""
from __future__ import annotations

import re

# Interstitial / error-page / paywall-stub phrases (lower case, whitespace-normalised).
_PHRASES = (
    "verify you are human", "verifies you are not a bot", "performing security verification",
    "just a moment", "enable javascript and cookies", "checking your browser", "access denied",
    "you don't have permission to access", "automated script or search engine", "content blocked",
    "performance and security by cloudflare", "cloudflare_error", "ray id:", "are you a robot",
    "captcha", "unusual traffic from your", "purchase this article", "buy this article",
    "sign in to read", "get full access to this article", "subscribe to read",
)
_GENERIC_PHRASES = {"captcha", "just a moment"}
# Heading and optional UI controls only. Prose containing these words is not a wall.
_CHALLENGE_ENVELOPE = re.compile(
    r"(?:captcha(?: challenge)?|just a moment)[.!…]*(?: (?:continue|submit|verify|try again)[.!…]*)*"
)
SHORT_SOURCE_CHARS = 1_500          # a short page still needs an operational signal
MAX_INTERSTITIAL_CHARS = 6_000      # a longer page needs >= 3 distinct phrases
_OVERLAP_VETO = 0.6     # share of title words found in the text that proves it is the paper
_OVERLAP_MIN_LEN = 800  # ... once the text is long enough to be more than a stub
_WORD = re.compile(r"[a-z0-9]{4,}")

def unreadable_source(text: str, title: str = "") -> str | None:
    """Reason the cleaned ``text`` is a bot-wall/error/paywall page, else ``None``."""
    flat = " ".join(text.lower().split())
    hits = [p for p in _PHRASES if p in flat]
    if not hits or len(flat) >= MAX_INTERSTITIAL_CHARS or (len(flat) >= SHORT_SOURCE_CHARS and len(hits) < 3):
        return None
    if all(hit in _GENERIC_PHRASES for hit in hits) and not _CHALLENGE_ENVELOPE.fullmatch(flat):
        return None  # incidental language, not an operational envelope
    heading, _, remainder = text.strip().partition('\n')
    if hits == ['access denied'] and heading.strip().casefold() == hits[0] and remainder.strip():
        return None  # an access-themed heading alone does not classify the prose that follows
    words = set(_WORD.findall(title.lower()))
    if len(flat) >= _OVERLAP_MIN_LEN and words and sum(w in flat for w in words) / len(words) >= _OVERLAP_VETO:
        return None
    return f"bot-wall or error page, not the paper (matched {hits[0]!r}; {len(flat)} chars)"
