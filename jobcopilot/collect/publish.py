"""The slim file the website reads: data/site_jobs.jsonl.

The full working file (data/jobs_live.jsonl, about 330 MB for 96,000 jobs) never goes to git; it lives
gzipped in the Actions cache. This file holds only what the Today page can show: live, S0 pass, visa not
CLOSED, the best `site.max_jobs` by visa then S1, descriptions cut to SITE_DESCRIPTION_LIMIT.
"""

from __future__ import annotations

import json
import os
from dataclasses import replace
from pathlib import Path

from jobcopilot.models import Job, Status, Visa

SITE_FILE = "site_jobs.jsonl"
REJECTED_FILE = SITE_FILE + ".rejected"
# A run whose site file would hold less than this share of the published one is held back once: the new
# file is kept beside it as site_jobs.jsonl.rejected and the site keeps the previous jobs. A second run in a
# row that is as small is published, so a real drop (closures, a smaller site.max_jobs) waits one run only.
# Engineering starting values, not measured facts.
SHRINK_LIMIT = 0.5
SHRINK_MIN_PREVIOUS = 200   # below this many published jobs the guard is off (first runs, tests)


def _lines(path: Path) -> int:
    try:
        with open(path, "rb") as fh:
            return sum(1 for _ in fh)
    except OSError:
        return 0
SITE_DESCRIPTION_LIMIT = 1500  # characters; the full text stays in the working file
DEFAULT_MAX_JOBS = 3000
VISA_ORDER = {Visa.OPEN.value: 0, Visa.CHECK.value: 1}


class SiteSet:
    """The best `max_jobs` jobs to publish, gathered while the jobs stream past (slice 4.5); copies with the
    description cut to SITE_DESCRIPTION_LIMIT, so the input jobs are not changed."""

    def __init__(self, max_jobs: int, max_jobs_europe: int = 0, in_europe=None, max_jobs_fit: int = 0,
                 min_fit: float = 0.0, max_jobs_india: int = 0, in_india=None, max_jobs_family: int = 0,
                 max_jobs_target: int = 0, target_families: tuple = (), max_jobs_separate: int = 0, in_separate=None):
        """Three lists, published as one file:
        the global list (`max_jobs` by visa then S1, as before);
        the fit list (`max_jobs_fit` by Job.fit_score over every market, so any market view is a filter);
        the Europe reserve (`max_jobs_europe` by fit_score among jobs `in_europe(job)` accepts: the global
        list held only 995 Europe jobs of 3,000 on 14 Nov 2026);
        the India reserve (`max_jobs_india`, the same way for jobs `in_india(job)` accepts: the published file of
        18 Nov 2026 held 10 India jobs of 7,823, 3 of them in fact in Indiana).
        A job under `min_fit` never enters the fit list or the market reserves.
        The family reserves (slice F.2): the best `max_jobs_family` by visa then S1 for each primary family
        (F1 to F9) and for REVIEW, passed to add(); fit is not used, because fit_score measures only the AI
        desired work and so ranks a research or analytics role at 0 (18 Nov 2026: 13 F8 jobs published).
        The target families (`target_families`) have a larger reserve, `max_jobs_target`, by fit.
        A job `in_separate(job)` accepts (a market kept apart) competes only for `max_jobs_separate` places of its own.
        In every list but the global one a senior or executive title comes last."""
        self.max_jobs = max_jobs
        self.picked: list[Job] = []
        self.in_europe = in_europe if max_jobs_europe > 0 else None
        self.max_jobs_europe = max_jobs_europe if in_europe else 0
        self.max_jobs_fit = max(0, max_jobs_fit)
        self.min_fit = min_fit
        self.picked_europe: list[Job] = []
        self.picked_fit: list[Job] = []
        self.europe_seen = 0
        self.in_india = in_india if max_jobs_india > 0 else None
        self.max_jobs_india = max_jobs_india if in_india else 0
        self.picked_india: list[Job] = []
        self.india_seen = 0
        self.max_jobs_family = max(0, max_jobs_family)
        self.picked_family: dict[str, list[Job]] = {}
        self.max_jobs_target = max(0, max_jobs_target)
        self.target_families = frozenset(target_families) if self.max_jobs_target else frozenset()
        self.in_separate = in_separate if max_jobs_separate > 0 else None
        self.max_jobs_separate = max_jobs_separate
        self.picked_separate: list[Job] = []

    @staticmethod
    def order(job: Job) -> tuple:
        return VISA_ORDER.get(job.visa, 2), -job.s1_score, job.id

    @staticmethod
    def senior(job: Job) -> bool:
        return job.seniority in ("senior", "executive")

    def by_fit(self, job: Job) -> tuple:
        return (self.senior(job), -job.fit_score, *self.order(job))

    def by_family(self, job: Job) -> tuple:
        return (self.senior(job), *self.order(job))

    def by_route(self, job: Job) -> tuple:
        return (VISA_ORDER.get(job.visa, 2), *self.by_fit(job))

    def _family_list(self, code: str) -> tuple:
        """(size, order) of one family's reserve."""
        return (self.max_jobs_target, self.by_fit) if code in self.target_families else (self.max_jobs_family, self.by_family)

    def add(self, job: Job, family: str = "") -> None:
        if job.status != Status.LIVE.value or not job.s0_pass or job.visa == Visa.CLOSED.value or self.max_jobs <= 0:
            return
        slim = replace(job, description=job.description[:SITE_DESCRIPTION_LIMIT])
        fits = job.fit_score >= self.min_fit and job.fit_score > 0
        if self.in_separate is not None and self.in_separate(job):
            if fits or job.visa == Visa.OPEN.value:
                self.picked_separate.append(slim)
            if len(self.picked_separate) >= 2 * self.max_jobs_separate:
                self.picked_separate.sort(key=self.by_route)
                del self.picked_separate[self.max_jobs_separate:]
            return
        self.picked.append(slim)
        if self.max_jobs_fit and fits:
            self.picked_fit.append(slim)
        if self.in_europe is not None and self.in_europe(job):
            self.europe_seen += 1
            if fits:
                self.picked_europe.append(slim)
        if self.in_india is not None and self.in_india(job):
            self.india_seen += 1
            if fits:
                self.picked_india.append(slim)
        size, order = self._family_list(family)
        if size and family:
            bucket = self.picked_family.setdefault(family, [])
            bucket.append(slim)
            if len(bucket) >= 2 * size:
                bucket.sort(key=order)
                del bucket[size:]
        if (len(self.picked) >= 2 * self.max_jobs or len(self.picked_europe) >= 2 * max(self.max_jobs_europe, 1)
                or len(self.picked_fit) >= 2 * max(self.max_jobs_fit, 1)
                or len(self.picked_india) >= 2 * max(self.max_jobs_india, 1)):
            self._trim()

    def _trim(self) -> None:
        self.picked.sort(key=self.order)
        del self.picked[self.max_jobs:]
        self.picked_europe.sort(key=self.by_fit)
        del self.picked_europe[self.max_jobs_europe:]
        self.picked_fit.sort(key=self.by_fit)
        del self.picked_fit[self.max_jobs_fit:]
        self.picked_india.sort(key=self.by_fit)
        del self.picked_india[self.max_jobs_india:]
        for code, bucket in self.picked_family.items():
            size, order = self._family_list(code)
            bucket.sort(key=order)
            del bucket[size:]
        self.picked_separate.sort(key=self.by_route)
        del self.picked_separate[self.max_jobs_separate:]

    def jobs(self) -> list[Job]:
        """Best first: the global list, plus the fit-list and reserve jobs it does not already hold."""
        self._trim()
        seen = {j.id for j in self.picked}
        extra = []
        family = [j for code in sorted(self.picked_family) for j in self.picked_family[code]]
        for j in self.picked_fit + self.picked_europe + self.picked_india + family + self.picked_separate:
            if j.id not in seen:
                seen.add(j.id)
                extra.append(j)
        return sorted(self.picked + extra, key=self.order)

    held_back: str = ""   # why the last write() kept the previous site file, or ""

    def write(self, data_dir: Path) -> int:
        """Writes data/site_jobs.jsonl (best first) and returns the number of jobs built. When the file would
        shrink below SHRINK_LIMIT of the published one for the first run in a row, it goes to
        site_jobs.jsonl.rejected instead and `held_back` says why."""
        out = self.jobs()
        path, rejected = data_dir / SITE_FILE, data_dir / REJECTED_FILE
        previous = _lines(path)
        self.held_back = ""
        target = path
        if (previous >= SHRINK_MIN_PREVIOUS and len(out) < SHRINK_LIMIT * previous and not rejected.exists()):
            target = rejected
            self.held_back = (f"site file held back: {len(out)} jobs against {previous} published (below "
                              f"{SHRINK_LIMIT:.0%}); the site keeps the previous jobs, the new file is {REJECTED_FILE}, "
                              f"and the next run publishes if it is as small")
        tmp = target.with_suffix(target.suffix + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            for j in out:
                fh.write(json.dumps(j.to_dict(), ensure_ascii=False, sort_keys=True) + "\n")
        os.replace(tmp, target)
        if target == path and rejected.exists():
            rejected.unlink()
        return len(out)


def site_jobs(jobs: list[Job], max_jobs: int) -> list[Job]:
    """Copies of the jobs to publish, best first; the input jobs are not changed."""
    site = SiteSet(max_jobs)
    for j in jobs:
        site.add(j)
    return site.jobs()


def max_jobs_from_config() -> int:
    from jobcopilot import config
    return int((config.preferences().get("site") or {}).get("max_jobs", DEFAULT_MAX_JOBS))


def reserves_from_config() -> dict:
    """Keyword arguments for SiteSet from preferences.yaml site.max_jobs_europe, max_jobs_india, max_jobs_fit,
    max_jobs_family, max_jobs_target and max_jobs_separate."""
    from jobcopilot import config
    from jobcopilot.shortlist.build import europe_member, india_member
    site = config.preferences().get("site") or {}
    from jobcopilot.match import families
    from jobcopilot.shortlist.build import job_country
    apart = config.separate_markets()
    europe = int(site.get("max_jobs_europe", 0))
    india = int(site.get("max_jobs_india", 0))
    return {"max_jobs_europe": europe, "in_europe": europe_member() if europe > 0 else None,
            "max_jobs_fit": int(site.get("max_jobs_fit", 0)),
            "max_jobs_india": india, "in_india": india_member() if india > 0 else None,
            "max_jobs_family": int(site.get("max_jobs_family", 0)),
            "max_jobs_target": int(site.get("max_jobs_target", 0)), "target_families": families.rules().target_families,
            "max_jobs_separate": int(site.get("max_jobs_separate", 0)) if apart else 0,
            "in_separate": lambda job: job_country({"country": job.country, "location_raw": job.location_raw}) in apart}


def write_site_jobs(data_dir: Path, jobs: list[Job], max_jobs: int) -> int:
    """Writes data/site_jobs.jsonl (best first) and returns the number of jobs in it."""
    site = SiteSet(max_jobs)
    for j in jobs:
        site.add(j)
    return site.write(data_dir)
