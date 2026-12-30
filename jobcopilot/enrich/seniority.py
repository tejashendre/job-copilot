"""Seniority from the title alone: intern | junior | mid | senior | executive | "".

Title words are language data, not preferences, so they live here. "" means the title says nothing.
"""

from __future__ import annotations

import re

_RULES = [  # first match wins, most specific first
    ("intern", r"\b(intern|internship|stagiaire|stage|praktikum|praktikant|werkstudent(?:in)?|working student|student assistant|apprentice|trainee|becario|apprenti|alternance|stagiair)\b"),
    ("executive", r"\b(vp|vice president|chief|cxo|ceo|cto|cfo|coo|cmo|head of|director|directeur|directrice|direktor|leiter|leiterin|geschäftsführer|managing director|general manager|directora?)\b"),
    ("senior", r"\b(senior|sr|lead|principal|staff|expert|confirmé|erfahren|sénior)\b"),
    ("junior", r"\b(junior|jr|entry[- ]level|graduate|débutant|berufseinsteiger|einsteiger|nachwuchs)\b"),
    ("mid", r"\b(mid[- ]level|intermediate|ii|iii)\b"),
]


# "stage" means internship in French, but not in "early stage", "growth-stage", "stage manager".
_NOT_INTERN_STAGE = re.compile(r"\b(early|late|growth|seed|multi|later|mid|pre)[- ]stage\b|\bstage[- ](manager|management|technician|crew)\b")


def seniority_from_title(title: str) -> str:
    t = _NOT_INTERN_STAGE.sub(" ", (title or "").lower())
    for level, pattern in _RULES:
        if re.search(pattern, t):
            return level
    return ""


_LEVEL_WORDS = re.compile("|".join(pattern for level, pattern in _RULES if level != "intern"), re.I)


def without_level_words(title: str) -> str:
    """The title without its level words ("Senior", "Head of", "II"), case kept: what names the role."""
    return _LEVEL_WORDS.sub(" ", title or "")
