"""One `jobcopilot collect` run: boards and feeds -> SmartRecruiters descriptions -> enrichment -> reposts.

The runner (collect/runner.py) fetches and merges; this module adds the stages that need the merged job
set and rewrites data/jobs_live.jsonl once at the end. Each stage reports a count.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import httpx

from jobcopilot.collect import runner
from jobcopilot.collect.common import TIMEOUT, BoardError
from jobcopilot.enrich import enrich_job
from jobcopilot.enrich.descriptions import refetch_description
from jobcopilot.enrich.reposts import repost_counts
from jobcopilot.models import Ats, Job, RunHealth

log = logging.getLogger(__name__)

MAX_REFETCH = 200  # SmartRecruiters posting requests per run; the rest wait for the next run
REFETCH_STOP_AFTER = 5  # consecutive refetch failures before the stage stops; the rest wait for the next run


@dataclass
class PipelineReport:
    health: RunHealth
    descriptions_refetched: int = 0
    descriptions_failed: int = 0
    descriptions_pending: int = 0
    enriched: int = 0
    reposts: int = 0
    stage_notes: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        h = self.health
        out = [
            f"boards:   {h.boards_ok} ok, {len(h.boards_failed)} failed",
            f"feeds:    {h.per_ats.get('feed', {}).get('ok', 0)} ok, {h.per_ats.get('feed', {}).get('failed', 0)} failed, "
            f"{h.per_ats.get('feed', {}).get('jobs', 0)} jobs",
            f"merge:    {h.jobs_seen} seen, {h.jobs_live} live, {h.jobs_closed} closed",
            f"descriptions: {self.descriptions_refetched} refetched, {self.descriptions_failed} failed, "
            f"{self.descriptions_pending} pending",
            f"enrich:   {self.enriched} jobs",
            f"reposts:  {self.reposts} jobs flagged",
        ]
        return out + [f"note: {n}" for n in self.stage_notes] + [f"failed {f}" for f in h.boards_failed]


def _optional_rates() -> dict[str, float] | None:
    from jobcopilot.enrich import fx
    try:
        return fx.load_rates()
    except (OSError, ValueError, KeyError):
        return None


def _optional_skills():
    from jobcopilot.enrich import esco
    if not esco.DEFAULT_CACHE.exists():
        return None
    return esco.SkillMatcher.from_csv(esco.DEFAULT_CACHE)


def collect(data_dir: Path, *, now: datetime | None = None, fetch: runner.FetchFn | None = None,
            client: httpx.Client | None = None, rates: dict[str, float] | None = None, skills=None,
            use_feeds: bool = True, refetch: Callable[[Job, httpx.Client | None], str] = refetch_description,
            sleep: Callable[[float], None] = runner.time.sleep) -> PipelineReport:
    jobs_path = data_dir / "jobs_live.jsonl"
    previous = runner.load_jobs(jobs_path)
    known_text = {j.id: j.description for j in previous if j.description}

    health = runner.run(data_dir, now=now, fetch=fetch, sleep=sleep, use_feeds=use_feeds)
    report = PipelineReport(health)
    jobs = runner.load_jobs(jobs_path)

    own_client = client is None
    client = client or httpx.Client(timeout=TIMEOUT, follow_redirects=True)
    try:
        _fill_descriptions(jobs, known_text, report, client, refetch)
    finally:
        if own_client:
            client.close()

    rates = rates if rates is not None else _optional_rates()
    skills = skills if skills is not None else _optional_skills()
    if rates is None:
        report.stage_notes.append("no config/fx_rates.yaml: salaries stay unconverted")
    if skills is None:
        report.stage_notes.append("no ESCO cache: skills left empty (python3 -m jobcopilot.enrich.esco)")
    for j in jobs:
        enrich_job(j, rates=rates, skills=skills)
    report.enriched = len(jobs)

    live_ids = {j.id for j in jobs}
    history = [j for j in previous if j.id not in live_ids]  # closed since the last run
    counts = repost_counts(jobs, history)
    for j in jobs:
        j.repost_count = counts.get(j.id, 0)
    report.reposts = len(counts)

    runner.save_jobs(jobs_path, jobs)
    return report


def _fill_descriptions(jobs: list[Job], known_text: dict[str, str], report: PipelineReport,
                       client: httpx.Client, refetch) -> None:
    """SmartRecruiters lists carry no text: reuse yesterday's, else fetch (capped per run, errors kept visible)."""
    budget = MAX_REFETCH
    streak = 0
    for j in jobs:
        if j.ats != Ats.SMARTRECRUITERS.value or j.description:
            continue
        if j.id in known_text:
            j.description = known_text[j.id]
            continue
        if budget <= 0 or streak >= REFETCH_STOP_AFTER:
            report.descriptions_pending += 1
            continue
        budget -= 1
        try:
            j.description = refetch(j, client)
            report.descriptions_refetched += 1
            streak = 0
        except BoardError as exc:
            streak += 1
            report.descriptions_failed += 1
            log.warning("refetch %s: %s", j.id, exc)
