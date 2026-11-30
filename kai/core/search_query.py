"""Deterministic cleanup for web search queries."""

from __future__ import annotations

import re

_LEADING_PHRASES_RE = re.compile(
    r"^(?:"
    r"hey\s+kai|hi\s+kai|hello\s+kai|"
    r"could\s+you\s+please|can\s+you\s+please|would\s+you\s+please|"
    r"do\s+you\s+know\s+about|do\s+you\s+know|do\s+you|"
    r"could\s+you|can\s+you|would\s+you|"
    r"tell\s+me\s+about|tell\s+about|"
    r"what\s+is|what's|who\s+is|who's|"
    r"please|hello|hey|hi|kai"
    r")(?:\s*[,!:]\s*|\s+|$)",
    re.IGNORECASE,
)

_LEADING_ARTICLE_RE = re.compile(r"^(?:the|a|an)\s+", re.IGNORECASE)
_TRAILING_PLEASE_RE = re.compile(r"\s+please$", re.IGNORECASE)


def clean_search_query(query: str) -> str:
    """Strip greetings and conversational filler from a search query when a topic remains."""
    original = " ".join((query or "").split()).strip()
    if not original:
        return ""

    cleaned = original
    stripped_any = False
    while True:
        match = _LEADING_PHRASES_RE.match(cleaned)
        if not match:
            break
        cleaned = cleaned[match.end():].strip()
        stripped_any = True

    if stripped_any:
        cleaned = _LEADING_ARTICLE_RE.sub("", cleaned, count=1).strip()

    cleaned = cleaned.rstrip("?").strip()
    cleaned = _TRAILING_PLEASE_RE.sub("", cleaned).strip()
    cleaned = " ".join(cleaned.split())

    if len(cleaned) < 2:
        return original
    return cleaned
