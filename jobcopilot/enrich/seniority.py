"""Seniority from the title alone: intern | junior | mid | senior | executive | "".

Title words are language data, not preferences, so they live here. "" means the title says nothing.
"""

from __future__ import annotations

import re

# French "stage" (internship), but not the English company stage in "Early Stage" or "Growth-Stage"
_STAGE = r"(?<!early )(?<!early-)(?<!late )(?<!late-)(?<!growth )(?<!growth-)stage"

_RULES = [  # first match wins, most specific first
    ("intern", r"\b(intern|internship|stagiaire|" + _STAGE + r"|praktikum|praktikant|werkstudent|trainee|becario|apprenti|alternance|stagiair)\b"),
    ("executive", r"\b(vp|vice president|chief|cxo|ceo|cto|cfo|coo|cmo|head of|director|directeur|directrice|direktor|leiter|leiterin|geschäftsführer|managing director|general manager|directora?)\b"),
    ("senior", r"\b(senior|sr|lead|principal|staff|expert|confirmé|erfahren|sénior)\b"),
    ("junior", r"\b(junior|jr|entry[- ]level|graduate|débutant|berufseinsteiger|einsteiger|nachwuchs)\b"),
    ("mid", r"\b(mid[- ]level|intermediate|ii|iii)\b"),
]


def seniority_from_title(title: str) -> str:
    t = (title or "").lower()
    for level, pattern in _RULES:
        if re.search(pattern, t):
            return level
    return ""
