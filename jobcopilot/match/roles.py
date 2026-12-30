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
    re.compile(rf"\b(?:{_STACK})\s+(?:development\s+)?(?:{_BUILDER})\b"),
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


# Customer-facing engineering: the title says the engineer works with clients (Forward Deployed Engineer,
# Applied AI Engineer, Implementation Engineer, Value Engineer). Kept for S1 and the shortlist, where heavy
# technical depth makes it TECHNICAL STRETCH instead of a drop. "Model Deployment" alone is not customer-facing.
# Consultant, presales and field-application titles work with clients too (measured on live titles 18 Nov 2026:
# about 250 jobs such as "AI Engineer / Consultant" and "Field Application Engineer - AI"). "Consulting" alone is
# not: it is mostly a company or unit name ("Senior Java Developer - Tieto Tech Consulting"), and so are
# "client" and "delivery" ("Client Platform Engineer", "Continuous Delivery").
_CUSTOMER_FACING = re.compile(
    r"\bforward[- ]deployed\b|\bapplied ai\b|\bimplementation\b|\bsolutions?\b|\bcustomer\b|\bonboarding\b|"
    r"\bvalue engineer|\bdeployment (?:engineer|strateg|specialist|consultant)|\bconsultants?\b|\bpre[- ]?sales\b|"
    r"\bfield (?:applications?|software|ai|ml|solutions?) engineer")
# An AI title in a consulting or advisory unit ("Lead AI Engineer, IT-Consulting", "Deals Advisory - AI Engineer"):
# the AI work is delivered to clients, the consulting path the owner chose on 18 Nov 2026.
_AI_CONSULTING = re.compile(r"^(?=.*\b(?:ai|genai|gen ai|generative ai|llm)\b).*\b(?:consulting|consult|advisory)\b")


def engineering_build_role(title: str) -> str:
    """The matched title words, or "" when the title is not clearly a coding role."""
    low = (title or "").lower()
    if _CUSTOMER_FACING.search(low) or _AI_CONSULTING.search(low):
        return ""
    t = _NOT_CODING.sub(" ", (title or "").lower())
    for rule in _RULES:
        m = rule.search(t)
        if m:
            return m.group(0).strip()
    return ""


# Regulated professions: the title names a job that needs a local licence. Title words are language data.
# Narrow on purpose: "Doctor of ..." (a degree), "Legal Counsel" or "Teacher Trainer" are kept for S1.
_REGULATED = re.compile(
    r"\b(?:doctors?(?!\s+of\b)|physicians?|m[ée]decins?|[aä]rzt(?:in)?|[äa]rzte|fach[aä]rzt(?:in)?|"
    r"nurses?|infirmi(?:er|ère|eres|ers)|pflegefachkr[aä]ft(?:e)?|pflegefachfrau|pflegefachmann|krankenschwester|krankenpfleger|"
    r"pharmacists?|pharmaci(?:en|enne)s?|apotheker(?:in)?|"
    r"lawyers?|avocat(?:e)?s?|rechtsanw[aä]lt(?:in|e)?|solicitors?|"
    r"(?:licensed|certified|qualified)\s+teachers?)\b"
)


def regulated_profession(title: str) -> str:
    """The matched title words when the title names a regulated profession, else ""."""
    m = _REGULATED.search((title or "").lower())
    return m.group(0).strip() if m else ""
