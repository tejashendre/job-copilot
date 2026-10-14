"""Enrichment results by hash of title + description + location, so an unchanged job is not enriched again
(language detection is the slow part). The cache is valid for one context: the FX rates, the ESCO skill
file and the source of the enrich package. Any change there starts an empty cache, so a corrected rule
still reaches every job. Stored as JSON. An entry is kept while it was used within KEEP_DAYS: S0-dropped jobs
are stored as minimal records and not enriched again until their board is read, which for a tier-2 board is
once a week, so pruning to the jobs of one run would enrich every dropped job again each week."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

from jobcopilot.enrich import enrich_job
from jobcopilot.models import Job

FIELDS = ("language", "seniority", "country", "salary_min", "salary_max", "salary_currency", "salary_period",
          "salary_eur_year", "salary_source", "salary_variable_eur_year", "salary_variable_raw", "years_asked",
          "languages_required", "skills")
SALARY_FIELDS = tuple(f for f in FIELDS if f.startswith("salary_") and not f.startswith("salary_variable"))
# Tier-2 boards are read once in 7 days and an unconfirmed board job closes after 8 (preferences
# freshness.board_job_unverified_days), so an entry unused for twice the rotation belongs to a closed job.
KEEP_DAYS = 14
USED = "_used"   # day ordinal of the entry's last use, stored with the entry


def code_version() -> str:
    """Hash of the enrich package source: a rule change invalidates the cache."""
    h = hashlib.sha256()
    for p in sorted(Path(__file__).parent.glob("*.py")):
        h.update(p.name.encode())
        h.update(p.read_bytes())
    return h.hexdigest()[:16]


def make_context(rates: dict[str, float] | None, skills_id: str = "") -> str:
    raw = json.dumps({"rates": rates, "skills": skills_id, "code": code_version()}, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


class EnrichCache:
    def __init__(self, path: Path | None = None, context: str = "", today: date | None = None):
        self.path = path
        self.context = context
        self.today = (today or date.today()).toordinal()
        self.entries: dict[str, dict] = {}
        self.used: set[str] = set()
        self.hits = 0
        self.misses = 0
        self.dirty = False
        if path is not None and path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raw = {}
            if isinstance(raw, dict) and raw.get("context") == context and isinstance(raw.get("entries"), dict):
                self.entries = raw["entries"]

    @staticmethod
    def key(job: Job) -> str:
        # A salary given in the source's own fields is kept as data, so it is part of the key.
        raw = "\x1f".join((job.title or "", job.description or "", job.location_raw or "",
                           "posting" if job.salary_source == "posting" else ""))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

    def enrich(self, job: Job, *, rates: dict[str, float] | None = None, skills=None) -> Job:
        k = self.key(job)
        self.used.add(k)
        entry = self.entries.get(k)
        if entry is None:
            self.misses += 1
            enrich_job(job, rates=rates, skills=skills)
            self.entries[k] = {**{f: getattr(job, f) for f in FIELDS}, USED: self.today}
            self.dirty = True
            return job
        self.hits += 1
        if entry.get(USED) != self.today:
            entry[USED] = self.today
            self.dirty = True
        posting = job.salary_source == "posting"
        for f in FIELDS:
            if posting and f in SALARY_FIELDS:
                continue
            if f == "country" and job.country:
                continue
            v = entry[f]
            setattr(job, f, list(v) if isinstance(v, list) else v)
        return job

    def save(self) -> None:
        if self.path is None:
            return
        oldest = self.today - KEEP_DAYS
        stale = [k for k, v in self.entries.items() if k not in self.used and v.get(USED, 0) < oldest]
        for k in stale:  # entries of jobs that are gone
            del self.entries[k]
        self.dirty = self.dirty or bool(stale)
        if not self.dirty and self.path.exists():
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"context": self.context, "entries": self.entries}), encoding="utf-8")
        self.dirty = False
