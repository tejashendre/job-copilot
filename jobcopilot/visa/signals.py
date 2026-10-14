"""Layer 3: positive and negative visa phrases in the posting text, quoted as found.

The phrases live in config/visa_rules.yaml under `signals`, never in code.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Words that turn a positive phrase around when they sit just before it ("no visa sponsorship").
_NEGATION = re.compile(r"(?:\b(?:no|not|never|unable|cannot|kein\w*|pas|sans|sin|ohne|nicht)\b|n't)\W*(?:\w+\W+){0,3}$",
                       re.IGNORECASE)
_WORD_TAIL = re.compile(r"\w*")
QUOTE_LIMIT = 120


@dataclass
class Signals:
    positive: list[str] = field(default_factory=list)  # quoted text from the posting
    negative: list[str] = field(default_factory=list)


class SignalMatcher:
    def __init__(self, phrases: dict[str, list[str]]):
        self.positive = [_compile(p) for p in phrases.get("positive", [])]
        self.negative = [_compile(p) for p in phrases.get("negative", [])]

    def find(self, text: str) -> Signals:
        text = re.sub(r"\s+", " ", (text or "").replace("’", "'"))
        low = text.lower()
        low = low if len(low) == len(text) else None   # lowercasing kept every position: the fast path applies
        neg_spans = _spans(self.negative, text, low)
        out = Signals(negative=_quotes(neg_spans, text))
        pos_spans = []
        for start, end in _spans(self.positive, text, low):
            if any(start < n_end and n_start < end for n_start, n_end in neg_spans):
                continue
            if _NEGATION.search(text[max(0, start - 40):start]):
                continue
            pos_spans.append((start, end))
        out.positive = _quotes(pos_spans, text)
        return out


def _compile(pattern: str) -> tuple[re.Pattern, re.Pattern | None]:
    """The phrase case-insensitive, and, when its source has no capital letter (so no escape such as \\S),
    also case-sensitive for lowercased text: the same matches about 4x faster than re.I, which kept the visa
    stage at minutes for 280,000 S0-pass jobs (slice 4.4)."""
    return re.compile(pattern, re.IGNORECASE), (re.compile(pattern) if pattern == pattern.lower() else None)


def _spans(patterns: list[tuple[re.Pattern, re.Pattern | None]], text: str, low: str | None) -> list[tuple[int, int]]:
    spans = []
    for any_case, lower_case in patterns:
        pat, hay = (lower_case, low) if low is not None and lower_case is not None else (any_case, text)
        for m in pat.finditer(hay):
            end = _WORD_TAIL.match(hay, m.end()).end()  # "sponsor" -> "sponsorship"
            spans.append((m.start(), end))
    spans.sort()
    merged: list[tuple[int, int]] = []
    for start, end in spans:
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def _quotes(spans: list[tuple[int, int]], text: str) -> list[str]:
    seen: list[str] = []
    for start, end in spans:
        q = text[start:end].strip()[:QUOTE_LIMIT]
        if q.lower() not in (s.lower() for s in seen):
            seen.append(q)
    return seen
