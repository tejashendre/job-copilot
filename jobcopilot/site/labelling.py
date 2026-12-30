"""Label mode: one job at a time, one-click reasons, a queue that covers the range the AI must learn.

The labels are the evaluation set for phase 3 (task.md slice 3.2), so the queue mixes four kinds of
job instead of only the top of the list: the best-ranked, visa OPEN, priority countries and a
random spread. A label made of reason tags is faster to give and easier for the AI to learn from
than free text alone.
"""

from __future__ import annotations

import hashlib
import re

from jobcopilot.models import Job
from jobcopilot.site import store

# tag -> what the chip says. Order is the keyboard order (1-9, then the rest by click).
REASONS = {
    "language": "Needs a language I don't have",
    "too_senior": "Too senior / too much experience",
    "not_my_field": "Not my field",
    "cold_sales": "Cold-calling / quota sales",
    "engineering": "Engineering / coding job",
    "skills_gap": "Skills I don't have yet",
    "location_visa": "Location or visa unrealistic",
    "pay": "Pay too low",
    "company": "Company or industry not for me",
    "too_junior": "Too junior / internship-like",
    "my_lane": "Customer-facing, my lane",
    "good_stretch": "Good stretch, I'd go for it",
    "great_company": "Company I want",
    "ai_automation": "AI / automation work",
    "consulting": "Consulting / transformation",
}
PRIORITY_COUNTRIES = ("FR", "NL", "DE", "IE", "GB", "BE", "LU")
LANGUAGE_NAMES = {"en": "English", "de": "German", "fr": "French", "nl": "Dutch", "es": "Spanish",
                  "it": "Italian", "pt": "Portuguese", "sv": "Swedish", "da": "Danish", "no": "Norwegian",
                  "fi": "Finnish", "pl": "Polish", "cs": "Czech"}
BUCKETS = ("top", "open", "priority", "spread")

_DUTIES = re.compile(r"(responsibilit|what you.ll do|what you will do|your role|the role|your mission|"
                     r"vos missions|missions|aufgaben|deine aufgaben|tasks)", re.I)


def _group_key(job: Job) -> tuple[str, str]:
    return " ".join(job.company.lower().split()), " ".join(job.title.lower().split())


def _spread_order(job: Job) -> str:
    return hashlib.sha1(job.id.encode()).hexdigest()   # stable pseudo-random order


def candidates(jobs: list[Job], labels: dict[str, dict], skip: set[str]) -> list[Job]:
    """Live, S0-pass, visa not CLOSED, unlabelled, not skipped this session; one per company+title."""
    labelled_groups = {_group_key(j) for j in jobs if j.id in labels}
    seen: set[tuple[str, str]] = set()
    out = []
    for j in sorted(jobs, key=lambda j: (store.VISA_ORDER.get(j.visa, 3), -j.s1_score, j.id)):
        if j.status != "live" or not j.s0_pass or j.visa == "CLOSED" or j.id in labels or j.id in skip:
            continue
        key = _group_key(j)
        if key in seen or key in labelled_groups:
            continue
        seen.add(key)
        out.append(j)
    return out


def next_job(jobs: list[Job], labels: dict[str, dict], skip: set[str]) -> tuple[Job | None, str]:
    """The next job to label and the bucket it came from, rotating top / open / priority / spread."""
    pool = candidates(jobs, labels, skip)
    if not pool:
        return None, ""
    start = (len(labels) + len(skip)) % len(BUCKETS)
    for i in range(len(BUCKETS)):
        bucket = BUCKETS[(start + i) % len(BUCKETS)]
        if bucket == "top":
            return pool[0], bucket
        if bucket == "open":
            hit = next((j for j in pool if j.visa == "OPEN"), None)
        elif bucket == "priority":
            hit = next((j for j in pool if j.country in PRIORITY_COUNTRIES), None)
        else:
            hit = min(pool, key=_spread_order)
        if hit is not None:
            return hit, bucket
    return pool[0], "top"


def excerpt(job: Job, limit: int = 700) -> str:
    """The duties part of the description when there is a recognisable heading, else the start."""
    text = job.description or ""
    m = _DUTIES.search(text)
    start = m.start() if m else 0
    snippet = " ".join(text[start:start + limit].split())
    return snippet + ("..." if len(text) - start > limit else "")


def facts(job: Job) -> list[tuple[str, str]]:
    """What the system extracted, so a decision rarely needs the full posting."""
    out = [("Location", job.location_raw or job.country or "unknown")]
    if job.language:   # a posting written in German usually means the job runs in German
        out.append(("Posting written in", LANGUAGE_NAMES.get(job.language, job.language)))
    if job.remote:
        out.append(("Work mode", job.remote))
    out.append(("Visa", f"{job.visa or 'unknown'}" + (f" - {job.visa_reason}" if job.visa_reason else "")))
    if job.salary_eur_year:
        out.append(("Salary", f"about {job.salary_eur_year:,.0f} EUR/year"))
    if getattr(job, "salary_variable_raw", None):
        out.append(("Variable pay", str(job.salary_variable_raw)))
    if job.languages_required:
        out.append(("Languages required", ", ".join(job.languages_required)))
    if job.years_asked:
        out.append(("Years asked", f"{job.years_asked}+"))
    if job.seniority:
        out.append(("Seniority (from title)", job.seniority))
    if job.department:
        out.append(("Department", job.department))
    if job.repost_count:
        out.append(("Reposted", f"{job.repost_count} times"))
    return out


def reason_text(tags: list[str], note: str) -> str:
    parts = [REASONS[t] for t in tags if t in REASONS]
    if note.strip():
        parts.append(note.strip())
    return "; ".join(parts)
