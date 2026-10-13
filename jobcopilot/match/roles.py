"""Engineering build roles from the title alone: software or ML engineering where coding is the core job.

Title words are language data, not preferences, so they live here (as in enrich/seniority.py). Whether
such roles are dropped is the preference `hard_exclusions.engineering_build_roles` in preferences.yaml.
The match is narrow on purpose: an unclear title (Solutions Engineer, Engineering Manager, Business
Developer, Data Analyst) is kept and left to S1, because a wrong drop is never seen again.
"""

from __future__ import annotations

import re

_STACK = (r"software|backend|back[- ]end|frontend|front[- ]end|full[- ]?stack|mobile|ios|android|web|embedded|"
          r"firmware|platform|infrastructure|devops|site reliability|cloud|data|machine learning|ml|mlops|ai|llm|"
          r"deep learning|computer vision|nlp|test automation|qa automation|java|python|golang|go|rust|c\+\+|"
          r"\.net|react|node(?:\.js)?|php|ruby|scala|kotlin|swift|typescript|javascript")
_BUILDER = r"engineers?|developers?|entwickler(?:in)?|programmers?|ingénieurs?|développeur(?:se)?s?|desarrollador(?:a)?"

_RULES = [
    # "<stack> engineer", "Senior Backend Developer", "Data Engineer"; "Software Engineering Manager" stays
    re.compile(rf"\b(?:{_STACK})\s+(?:{_BUILDER})\b"),
    # "Engineer, Backend" / "Software Engineer - Python": builder word first, stack word after a comma or dash
    re.compile(rf"\b(?:engineer|developer)\s*[,\-–(]\s*(?:{_STACK})\b"),
    # single-word or local forms
    re.compile(r"\b(?:software[- ]?entwickler(?:in)?|softwareentwickler(?:in)?|ingénieur logiciel|"
               r"développeur(?:se)?|desarrollador(?:a)?|programmierer(?:in)?|programmer|sdet|"
               r"site reliability engineer|sre)\b"),
    # a bare "Developer" title; the non-coding uses are removed first (see _NOT_CODING)
    re.compile(r"\bdeveloper\b"),
]

# "Developer" that is not a coding job: Business / Sales / Curriculum Developer, Developer Relations, ...
_NOT_CODING = re.compile(
    r"\b(?:business|product|sales|curriculum|content|course|learning|talent|community|market|partner|relationship)"
    r"[- ]developers?\b|\bdevelopers?\s+(?:relations|advocate|experience|marketing|community|evangelist|success|"
    r"program|productivity|support|engagement)\b")


def engineering_build_role(title: str) -> str:
    """The matched title words, or "" when the title is not clearly a coding role."""
    t = _NOT_CODING.sub(" ", (title or "").lower())
    for rule in _RULES:
        m = rule.search(t)
        if m:
            return m.group(0).strip()
    return ""
