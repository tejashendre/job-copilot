"""S0 rules, 0 tokens: drop a job only for `hard_exclusions` and `markets` in config/preferences.yaml,
or because its posting is older than `freshness.max_job_age_days` (the purge of old jobs).

Everything else (years asked, degrees, preferred qualifications, tools, seniority below executive,
salary, visa) only ranks or informs and never drops a job here. A dropped job keeps its reason in
`s0_reason`; a kept job has `s0_pass=True` and an empty reason. Unknown inputs (no country, no
stated language level) never drop a job.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime

from jobcopilot import config
from jobcopilot.match.roles import engineering_build_role, regulated_profession
from jobcopilot.models import Job

# Language levels on one scale: a requirement "at fluent level" asks for C1, "native" for native.
_RANK = {"a1": 1, "a2": 2, "b1": 3, "b2": 4, "c1": 5, "c2": 6, "native": 7}
_REQUIRED_RANK = {"fluent": _RANK["c1"], "native": _RANK["native"]}  # weaker levels never drop a job
_ASKED_RANK = {**_REQUIRED_RANK, "professional": _RANK["b2"], "basic": _RANK["a2"]}


def _code_suffix(location: str, country: str) -> bool:
    """True when the country was read from a bare two-letter suffix ("New York, NY", "Atlanta, GA",
    "London, UK"): it may be a state or province code, so it is not clear enough to drop a job."""
    last = re.split(r"[,;|]", location or "")[-1].strip()
    return last.upper() == country


class S0Rules:
    def __init__(self, prefs: dict | None = None, today: date | None = None):
        """`today` switches the age rule on: without it (or without the config key) no job is too old."""
        prefs = config.preferences() if prefs is None else prefs
        self.today = today
        self.max_age_days = int((prefs.get("freshness") or {}).get("max_job_age_days") or 0)
        markets = prefs.get("markets") or {}
        off = {str(c).upper() for c in markets.get("switched_off") or []}
        self.markets = {str(c).upper() for name, codes in markets.items() if name != "switched_off"
                        for c in codes or []} - off
        terms = (prefs.get("remote") or {}).get("accept_region_terms") or []
        self.region = re.compile(r"\b(?:" + "|".join(re.escape(t.lower()) for t in terms) + r")\b") if terms else None
        hard = prefs.get("hard_exclusions") or {}
        self.internships = bool(hard.get("internships"))
        self.executive_titles = bool(hard.get("executive_titles"))
        self.engineering = bool(hard.get("engineering_build_roles"))
        self.regulated = bool(hard.get("regulated_professions"))
        except_ = hard.get("required_languages_except")
        self.language_rule = except_ is not None
        self.languages_ok = {str(c).lower() for c in except_ or []}
        self.own_levels = {str(k).lower(): _RANK.get(str(v).lower(), 0) for k, v in (prefs.get("languages") or {}).items()}

    def reason(self, job: Job) -> str:
        """Why S0 drops the job, or "" when it passes."""
        country = (job.country or "").upper()
        if (country and country not in self.markets and not self._remote_in_region(job)
                and not _code_suffix(job.location_raw, country)):
            return f"market: {country} is not in preferences markets"
        if self.internships and job.seniority == "intern":
            return "internship: the title names an intern or trainee role"
        if self.executive_titles and job.seniority == "executive":
            return "executive: the title names an executive role"
        if self.engineering:
            words = engineering_build_role(job.title)
            if words:
                return f'engineering: build role, title says "{words}"'
        if self.regulated:
            words = regulated_profession(job.title)
            if words:
                return f'regulated: licensed profession, title says "{words}"'
        if self.language_rule:
            missing = self.missing_language(job.languages_required)
            if missing:
                return f"language: {missing}"
        age = self._age_days(job)
        if age is not None and age > self.max_age_days:
            return f"stale: posted {age} days ago, over freshness.max_job_age_days ({self.max_age_days})"
        return ""

    def missing_language(self, required: list[str]) -> str:
        """The first required language the owner does not speak at that level ("de required at fluent level"),
        or "". Always "" when the language rule is off."""
        for item in required if self.language_rule else []:
            code, _, level = item.partition(":")
            need = _REQUIRED_RANK.get(level)
            if need and code not in self.languages_ok and self.own_levels.get(code, 0) < need:
                return f"{code} required at {level} level"
        return ""

    def below_level(self, required: list[str]) -> str:
        """The first required language the owner speaks below the level asked, at any level ("de asked at professional
        level"), or "". Softer than missing_language: for a question on the list, never a drop."""
        for item in required if self.language_rule else []:
            code, _, level = item.partition(":")
            need = _ASKED_RANK.get(level)
            if need and code not in self.languages_ok and self.own_levels.get(code, 0) < need:
                return f"{code} asked at {level} level"
        return ""

    def _age_days(self, job: Job) -> int | None:
        """Days since the posting date, or since the job was first seen when the source gives no date.
        None when the rule is off or there is no readable date: an unknown age never drops a job."""
        if self.today is None or self.max_age_days <= 0:
            return None
        stamp = job.posted_at or job.first_seen
        try:
            return (self.today - datetime.fromisoformat(stamp[:10]).date()).days if stamp else None
        except ValueError:
            return None

    def _remote_in_region(self, job: Job) -> bool:
        """A remote job outside the markets is kept when its location names an accepted region."""
        place = (job.location_raw or "").lower()
        remote = job.remote == "remote" or "remote" in place
        return bool(remote and self.region and self.region.search(place))

    def apply(self, job: Job) -> Job:
        job.s0_reason = self.reason(job)
        job.s0_pass = not job.s0_reason
        return job

    def apply_all(self, jobs: list[Job]) -> Counter:
        """Apply to every job; return drop counts per rule (the text before the first colon)."""
        drops: Counter = Counter()
        for job in jobs:
            self.apply(job)
            if not job.s0_pass:
                drops[job.s0_reason.split(":", 1)[0]] += 1
        return drops
