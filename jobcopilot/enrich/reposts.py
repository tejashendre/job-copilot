"""Repost detection: the same role under a new job id.

A repost is a job whose (company, normalised title, location) matches another job with a different
id, either live now or closed earlier. Several openings for the same role in the same place count
too: both mean "this role keeps being advertised", which is the ghost-job signal S0 reads.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable

from jobcopilot.models import Job


def _key(job: Job) -> tuple[str, str, str]:
    def norm(s: str) -> str:
        return " ".join(re.findall(r"\w+", (s or "").lower()))
    return norm(job.company), norm(job.title), norm(job.location_raw)


def signature(job: Job) -> int:
    """The repost key as one number (hash of the normalised tuple, stable within a run): the streamed pipeline
    counts jobs per key without holding 570,000 key tuples (slice 4.5)."""
    return hash(_key(job))


def repost_counts(jobs: Iterable[Job], history: Iterable[Job] = ()) -> dict[str, int]:
    """job id -> number of other distinct ids with the same key among `jobs` and `history`
    (earlier or closed jobs). Ids with no other match are absent."""
    ids_by_key: dict[tuple, set[str]] = defaultdict(set)
    jobs = list(jobs)
    for j in [*jobs, *history]:
        ids_by_key[_key(j)].add(j.id)
    out: dict[str, int] = {}
    for j in jobs:
        n = len(ids_by_key[_key(j)] - {j.id})
        if n:
            out[j.id] = n
    return out
