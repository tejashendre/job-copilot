"""Enrichment results by hash of title + description (its first STORED_DESCRIPTION_LIMIT characters) + location,
so an unchanged job is not enriched again (language detection is the slow part). The cache is valid for one
context: the FX rates, the ESCO skill file, any `extra` finder (the visa phrases) and the source of the enrich
package. Any change there starts an empty cache, so a corrected rule still reaches every job. An entry is kept
while it was used within KEEP_DAYS: S0-dropped jobs are stored as minimal records and not enriched again until
their board is read, which for a tier-2 board is once a week, so pruning to the jobs of one run would enrich
every dropped job again each week.

Slice 4.5: the working file keeps only the first STORED_DESCRIPTION_LIMIT characters of a description. A fresh
fetch is enriched on its full text, and the key covers only the stored part, so the stored job finds that
entry on later runs and is never enriched again on the cut text. For the same reason the cache also holds
what `extra` found in the full text (the visa engine's posting phrases).

File: one header line (JSON: context, format), then one line per entry: key, day ordinal of its last use and
the JSON of its fields, tab-separated. Entries stay JSON text in memory and are parsed on use: 570,000
parsed entries cost about a gigabyte on a 7 GB runner.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from collections.abc import Callable
from pathlib import Path

from jobcopilot.enrich import enrich_job
from jobcopilot.models import STORED_DESCRIPTION_LIMIT, Job

FIELDS = ("language", "seniority", "country", "salary_min", "salary_max", "salary_currency", "salary_period",
          "salary_eur_year", "salary_source", "salary_variable_eur_year", "salary_variable_raw", "years_asked",
          "coding_asked", "languages_required", "skills")
SALARY_FIELDS = tuple(f for f in FIELDS if f.startswith("salary_") and not f.startswith("salary_variable"))
# Tier-2 boards are read once in 7 days and an unconfirmed board job closes after 8 (preferences
# freshness.board_job_unverified_days), so an entry unused for twice the rotation belongs to a closed job.
KEEP_DAYS = 14
EXTRA = "_extra"   # what the `extra` finder returned for the full text, stored with the fields
FORMAT = 2         # 1 was one JSON object holding every entry


def code_version() -> str:
    """Hash of the enrich package source: a rule change invalidates the cache."""
    h = hashlib.sha256()
    for p in sorted(Path(__file__).parent.glob("*.py")):
        h.update(p.name.encode())
        h.update(p.read_bytes())
    return h.hexdigest()[:16]


def make_context(rates: dict[str, float] | None, skills_id: str = "", extra_id: str = "") -> str:
    raw = json.dumps({"rates": rates, "skills": skills_id, "extra": extra_id, "code": code_version()}, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


class EnrichCache:
    def __init__(self, path: Path | None = None, context: str = "", today: date | None = None,
                 extra: Callable[[Job], object] | None = None):
        """`extra(job)` runs with every enrichment, on the same text; its JSON-able result is kept with the entry."""
        self.path = path
        self.context = context
        self.extra = extra
        self.today = (today or date.today()).toordinal()
        self.entries: dict[str, tuple[int, str]] = {}   # key -> (day of last use before this run, JSON of the fields)
        self.used: set[str] = set()
        self.hits = 0
        self.misses = 0
        self.dirty = False
        if path is not None and path.exists():
            try:
                self._load(path)
            except (OSError, ValueError):
                self.entries = {}

    def _load(self, path: Path) -> None:
        with open(path, encoding="utf-8") as fh:
            head = json.loads(fh.readline(4096) or "null")   # bounded: an old one-object file is one huge line
            if not isinstance(head, dict) or head.get("format") != FORMAT or head.get("context") != self.context:
                return
            for line in fh:
                key, day, payload = line.rstrip("\n").split("\t", 2)
                self.entries[key] = (int(day), payload)

    @staticmethod
    def key(job: Job) -> str:
        # A salary given in the source's own fields is kept as data, so it is part of the key.
        raw = "\x1f".join((job.title or "", (job.description or "")[:STORED_DESCRIPTION_LIMIT], job.location_raw or "",
                           "posting" if job.salary_source == "posting" else ""))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

    def enrich(self, job: Job, *, rates: dict[str, float] | None = None, skills=None) -> Job:
        k = self.key(job)
        self.used.add(k)
        entry = self.entries.get(k)
        if entry is None:
            self.misses += 1
            enrich_job(job, rates=rates, skills=skills)
            values = {f: getattr(job, f) for f in FIELDS}
            if self.extra is not None:
                values[EXTRA] = self.extra(job)
            self.entries[k] = (self.today, json.dumps(values, ensure_ascii=False))
            self.dirty = True
            return job
        self.hits += 1
        if entry[0] != self.today:
            self.dirty = True
        values = json.loads(entry[1])
        posting = job.salary_source == "posting"
        for f in FIELDS:
            if posting and f in SALARY_FIELDS:
                continue
            if f == "country" and job.country:
                continue
            v = values[f]
            setattr(job, f, list(v) if isinstance(v, list) else v)
        return job

    def found(self, job: Job):
        """What `extra` found when the job's text was enriched (its full text, for a stored job); computed now
        when the entry has none. Call after enrich()."""
        entry = self.entries.get(self.key(job))
        values = json.loads(entry[1]) if entry else {}
        if EXTRA in values:
            return values[EXTRA]
        return self.extra(job) if self.extra is not None else None

    def close(self) -> None:
        """Save, then free the entries: the stages after enrichment do not need them (slice 4.5)."""
        self.save()
        self.entries, self.used = {}, set()

    def save(self) -> None:
        if self.path is None:
            return
        oldest = self.today - KEEP_DAYS
        stale = [k for k, (day, _) in self.entries.items() if k not in self.used and day < oldest]
        for k in stale:  # entries of jobs that are gone
            del self.entries[k]
        self.dirty = self.dirty or bool(stale)
        if not self.dirty and self.path.exists():
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"context": self.context, "format": FORMAT}) + "\n")
            for k, (day, payload) in self.entries.items():
                fh.write(f"{k}\t{self.today if k in self.used else day}\t{payload}\n")
        tmp.replace(self.path)
        self.dirty = False
