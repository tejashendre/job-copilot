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


def site_jobs(jobs: list[Job], max_jobs: int) -> list[Job]:
    """Copies of the jobs to publish, best first; the input jobs are not changed."""
    picked = [j for j in jobs
              if j.status == Status.LIVE.value and j.s0_pass and j.visa != Visa.CLOSED.value]
    picked.sort(key=lambda j: (VISA_ORDER.get(j.visa, 2), -j.s1_score, j.id))
    return [replace(j, description=j.description[:SITE_DESCRIPTION_LIMIT]) for j in picked[:max_jobs]]


def max_jobs_from_config() -> int:
    from jobcopilot import config
    return int((config.preferences().get("site") or {}).get("max_jobs", DEFAULT_MAX_JOBS))


def write_site_jobs(data_dir: Path, jobs: list[Job], max_jobs: int) -> int:
    """Writes data/site_jobs.jsonl (best first) and returns the number of jobs in it."""
    out = site_jobs(jobs, max_jobs)
    path = data_dir / SITE_FILE
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        for j in out:
            fh.write(json.dumps(j.to_dict(), ensure_ascii=False, sort_keys=True) + "\n")
    os.replace(tmp, path)
    return len(out)
