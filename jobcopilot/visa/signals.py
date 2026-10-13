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
        self.positive = [re.compile(p, re.IGNORECASE) for p in phrases.get("positive", [])]
        self.negative = [re.compile(p, re.IGNORECASE) for p in phrases.get("negative", [])]

    def find(self, text: str) -> Signals:
        text = re.sub(r"\s+", " ", (text or "").replace("’", "'"))
        neg_spans = _spans(self.negative, text)
        out = Signals(negative=_quotes(neg_spans, text))
        pos_spans = []
        for start, end in _spans(self.positive, text):
            if any(start < n_end and n_start < end for n_start, n_end in neg_spans):
                continue
            if _NEGATION.search(text[max(0, start - 40):start]):
                continue
            pos_spans.append((start, end))
        out.positive = _quotes(pos_spans, text)
        return out


def _spans(patterns: list[re.Pattern], text: str) -> list[tuple[int, int]]:
    spans = []
    for pat in patterns:
        for m in pat.finditer(text):
            end = _WORD_TAIL.match(text, m.end()).end()  # "sponsor" -> "sponsorship"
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
