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

    def __init__(self, max_jobs: int, max_jobs_europe: int = 0, europe_rank=None):
        """`europe_rank(job)` gives the desired-work score of a job that belongs in the Europe view, or None.
        The best `max_jobs_europe` by that score are published next to the global list: the global list is
        ordered by visa and S1 over every market and held only 995 Europe jobs of 3,000 on 14 Nov 2026."""
        self.max_jobs = max_jobs
        self.picked: list[Job] = []
        self.europe_rank = europe_rank if max_jobs_europe > 0 else None
        self.max_jobs_europe = max_jobs_europe if europe_rank else 0
        self.minimum = float(getattr(europe_rank, "minimum", 0.0)) if europe_rank else 0.0
        self.picked_europe: list[tuple[float, Job]] = []
        self.europe_scored = 0

    @staticmethod
    def order(job: Job) -> tuple:
        return VISA_ORDER.get(job.visa, 2), -job.s1_score, job.id

    def add(self, job: Job) -> None:
        if job.status != Status.LIVE.value or not job.s0_pass or job.visa == Visa.CLOSED.value or self.max_jobs <= 0:
            return
        slim = replace(job, description=job.description[:SITE_DESCRIPTION_LIMIT])
        self.picked.append(slim)
        if self.europe_rank is not None:
            score = self.europe_rank(job)
            if score is not None:
                self.europe_scored += 1
                if score >= self.minimum:
                    self.picked_europe.append((score, slim))
        if len(self.picked) >= 2 * self.max_jobs or len(self.picked_europe) >= 2 * max(self.max_jobs_europe, 1):
            self._trim()

    def _trim(self) -> None:
        self.picked.sort(key=self.order)
        del self.picked[self.max_jobs:]
        self.picked_europe.sort(key=lambda p: (-p[0], self.order(p[1])))
        del self.picked_europe[self.max_jobs_europe:]

    def jobs(self) -> list[Job]:
        """Best first: the global list, plus the Europe reserve jobs it does not already hold."""
        self._trim()
        have = {j.id for j in self.picked}
        return sorted(self.picked + [j for _, j in self.picked_europe if j.id not in have], key=self.order)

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


def europe_from_config() -> tuple[int, object]:
    """The size of the Europe reserve (preferences.yaml site.max_jobs_europe) and the function that ranks it."""
    from jobcopilot import config
    from jobcopilot.shortlist.build import reserve_ranker
    size = int((config.preferences().get("site") or {}).get("max_jobs_europe", 0))
    return size, (reserve_ranker() if size > 0 else None)


def write_site_jobs(data_dir: Path, jobs: list[Job], max_jobs: int) -> int:
    """Writes data/site_jobs.jsonl (best first) and returns the number of jobs in it."""
    site = SiteSet(max_jobs)
    for j in jobs:
        site.add(j)
    return site.write(data_dir)
