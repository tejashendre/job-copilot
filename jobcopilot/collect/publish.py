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
SITE_DESCRIPTION_LIMIT = 1500  # characters; the full text stays in the working file
DEFAULT_MAX_JOBS = 3000
VISA_ORDER = {Visa.OPEN.value: 0, Visa.CHECK.value: 1}


class SiteSet:
    """The best `max_jobs` jobs to publish, gathered while the jobs stream past (slice 4.5); copies with the
    description cut to SITE_DESCRIPTION_LIMIT, so the input jobs are not changed."""

    def __init__(self, max_jobs: int, max_jobs_europe: int = 0, in_europe=None, max_jobs_fit: int = 0,
                 min_fit: float = 0.0, max_jobs_india: int = 0, in_india=None, max_jobs_family: int = 0):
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
        desired work and so ranks a research or analytics role at 0 (18 Nov 2026: 13 F8 jobs published)."""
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

    @staticmethod
    def order(job: Job) -> tuple:
        return VISA_ORDER.get(job.visa, 2), -job.s1_score, job.id

    def by_fit(self, job: Job) -> tuple:
        return (-job.fit_score, *self.order(job))

    def add(self, job: Job, family: str = "") -> None:
        if job.status != Status.LIVE.value or not job.s0_pass or job.visa == Visa.CLOSED.value or self.max_jobs <= 0:
            return
        slim = replace(job, description=job.description[:SITE_DESCRIPTION_LIMIT])
        self.picked.append(slim)
        fits = job.fit_score >= self.min_fit and job.fit_score > 0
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
        if self.max_jobs_family and family:
            bucket = self.picked_family.setdefault(family, [])
            bucket.append(slim)
            if len(bucket) >= 2 * self.max_jobs_family:
                bucket.sort(key=self.order)
                del bucket[self.max_jobs_family:]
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
        for bucket in self.picked_family.values():
            bucket.sort(key=self.order)
            del bucket[self.max_jobs_family:]

    def jobs(self) -> list[Job]:
        """Best first: the global list, plus the fit-list and reserve jobs it does not already hold."""
        self._trim()
        seen = {j.id for j in self.picked}
        extra = []
        family = [j for code in sorted(self.picked_family) for j in self.picked_family[code]]
        for j in self.picked_fit + self.picked_europe + self.picked_india + family:
            if j.id not in seen:
                seen.add(j.id)
                extra.append(j)
        return sorted(self.picked + extra, key=self.order)

    def write(self, data_dir: Path) -> int:
        """Writes data/site_jobs.jsonl (best first) and returns the number of jobs in it."""
        out = self.jobs()
        path = data_dir / SITE_FILE
        tmp = path.with_suffix(path.suffix + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            for j in out:
                fh.write(json.dumps(j.to_dict(), ensure_ascii=False, sort_keys=True) + "\n")
        os.replace(tmp, path)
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
    """Keyword arguments for SiteSet from preferences.yaml site.max_jobs_europe, max_jobs_india, max_jobs_fit and
    max_jobs_family."""
    from jobcopilot import config
    from jobcopilot.shortlist.build import europe_member, india_member
    site = config.preferences().get("site") or {}
    europe = int(site.get("max_jobs_europe", 0))
    india = int(site.get("max_jobs_india", 0))
    return {"max_jobs_europe": europe, "in_europe": europe_member() if europe > 0 else None,
            "max_jobs_fit": int(site.get("max_jobs_fit", 0)),
            "max_jobs_india": india, "in_india": india_member() if india > 0 else None,
            "max_jobs_family": int(site.get("max_jobs_family", 0))}


def write_site_jobs(data_dir: Path, jobs: list[Job], max_jobs: int) -> int:
    """Writes data/site_jobs.jsonl (best first) and returns the number of jobs in it."""
    site = SiteSet(max_jobs)
    for j in jobs:
        site.add(j)
    return site.write(data_dir)
