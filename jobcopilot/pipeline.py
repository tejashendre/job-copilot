"""One `jobcopilot collect` run: boards and feeds (keyless and keyed) -> enrichment -> S0 -> SmartRecruiters
descriptions for S0 passers -> visa (S0 passers) -> reposts -> S0.5 pre-rank -> S1 -> tiers -> site file.

Work is bounded by what can reach the site, not by the size of the market (slice 4.4): an S0-dropped job is
stored as a minimal record (runner.MINIMAL_FIELDS) and is not enriched, judged or checked again until its
board is read; only the best `s1.max_embed_candidates` by pre-rank go to the embedding model.

The runner (collect/runner.py) fetches and merges; this module adds the stages that need the merged job
set and rewrites data/jobs_live.jsonl once at the end (sorted by id; `s1_score` carries the rank), then
data/site_jobs.jsonl (the slim file that is published). Each stage reports a count.
"""

from __future__ import annotations

import json
import logging
import threading
import sys
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import httpx

from jobcopilot import config
from jobcopilot.collect import runner
from jobcopilot.collect import publish
from jobcopilot.collect.common import TIMEOUT, BoardError
from jobcopilot.enrich.cache import EnrichCache, make_context
from jobcopilot.enrich.descriptions import refetch_description
from jobcopilot.enrich.reposts import repost_counts
from jobcopilot.match import S0Rules, S1Scorer, load_embedder
from jobcopilot.match.prerank import max_embed_candidates_from_config, prerank
from jobcopilot.match.s1 import EmbeddingCache, EmbedFn
from jobcopilot.models import Ats, Job, RunHealth
from jobcopilot.registry.store import read_companies, write_companies
from jobcopilot.visa import VisaEngine

log = logging.getLogger(__name__)

MAX_REFETCH = 6000  # SmartRecruiters posting requests per run; the rest wait for the next run
REFETCH_SECONDS = 900  # time budget of the refetch stage, so a backlog drains over runs without stretching one
S1_EMBED_SECONDS = 1200  # new S1 vectors per run (the model embeds ~16 texts/s on a laptop); newest jobs first
REFETCH_STOP_AFTER = 5  # consecutive refetch failures before the stage stops; the rest wait for the next run


@dataclass
class PipelineReport:
    health: RunHealth
    descriptions_refetched: int = 0
    descriptions_failed: int = 0
    descriptions_pending: int = 0
    descriptions_not_needed: int = 0  # dropped by S0, so no request is spent on them
    enriched: int = 0
    enrich_cached: int = 0   # served from the enrichment cache, not enriched again
    stage_seconds: dict[str, float] = field(default_factory=dict)
    reposts: int = 0
    s0_pass: int = 0
    s0_drops: Counter = field(default_factory=Counter)
    visa: Counter = field(default_factory=Counter)
    s1_scored: int = 0
    prerank: int = 0           # S0-pass jobs given a pre-rank score
    embed_candidates: int = 0  # of those, sent to the embedding model (top s1.max_embed_candidates)
    embed_cap: int = 0
    s1_waiting: int = 0        # candidates not embedded within the time budget
    tier1: int | None = None   # None = tiers not re-ranked (S1 skipped)
    site_jobs: int = 0
    stage_notes: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        h = self.health
        out = [
            f"boards:   {h.boards_ok} ok, {len(h.boards_failed)} failed",
            f"feeds:    {h.per_ats.get('feed', {}).get('ok', 0)} ok, {h.per_ats.get('feed', {}).get('failed', 0)} failed, "
            f"{h.per_ats.get('feed', {}).get('jobs', 0)} jobs",
            f"skipped:  {len(h.skipped)} keyed feeds" + (f" ({'; '.join(h.skipped)})" if h.skipped else ""),
            f"merge:    {h.jobs_seen} seen, {h.jobs_live} live, {h.jobs_closed} closed",
            f"enrich:   {self.enriched} jobs, {self.enriched - self.enrich_cached} enriched, {self.enrich_cached} from cache",
            f"s0:       {self.s0_pass} pass, {sum(self.s0_drops.values())} dropped"
            + (f" ({', '.join(f'{k} {n}' for k, n in sorted(self.s0_drops.items()))})" if self.s0_drops else ""),
            f"descriptions: {self.descriptions_refetched} refetched, {self.descriptions_failed} failed, "
            f"{self.descriptions_pending} pending, {self.descriptions_not_needed} not needed (S0 drop)",
            "visa:     " + ", ".join(f"{v} {self.visa.get(v, 0)}" for v in ("OPEN", "CHECK", "CLOSED"))
            + " (S0 pass only)",
            f"reposts:  {self.reposts} jobs flagged",
            f"prerank:  {self.prerank} S0-pass jobs ranked, top {self.embed_candidates} sent to S1 "
            f"(s1.max_embed_candidates {self.embed_cap})",
            f"s1:       {self.s1_scored} scored by embeddings, {self.prerank - self.s1_scored} keep the pre-rank score "
            f"({self.s1_waiting} of them wait for embedding)",
            "tiers:    " + (f"{self.tier1} boards tier 1" if self.tier1 is not None else "unchanged (no S1 scores)"),
            f"site:     {self.site_jobs} jobs in {publish.SITE_FILE}",
        ]
        if self.stage_seconds:
            out.append("timings:  " + ", ".join(f"{k} {v:.0f}s" for k, v in self.stage_seconds.items()))
        return (out + [f"note: {n}" for n in self.stage_notes] + [f"breaker {k}: {v}" for k, v in h.breakers.items()]
                + [f"failed {f}" for f in h.boards_failed])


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


def _memory_note() -> str:
    """Current and peak memory of this process, where Linux reports it (GitHub runners).
    Runs were killed for running out of memory (exit code 137, Oct 2026) with no trace of the peak."""
    try:
        with open("/proc/self/status", encoding="ascii") as fh:
            fields = dict(line.split(":", 1) for line in fh if line.startswith(("VmRSS", "VmHWM")))
    except OSError:
        return ""
    gb = {k: int(v.split()[0]) / 1024 ** 2 for k, v in fields.items()}
    return f", memory {gb.get('VmRSS', 0):.1f} GB (peak {gb.get('VmHWM', 0):.1f} GB)"


def collect(data_dir: Path, *, now: datetime | None = None, fetch: runner.FetchFn | None = None,
            client: httpx.Client | None = None, rates: dict[str, float] | None = None, skills=None,
            use_feeds: bool = True, refetch: Callable[[Job, httpx.Client | None], str] = refetch_description,
            sleep: Callable[[float], None] = runner.time.sleep, s0: S0Rules | None = None,
            visa: VisaEngine | None = None, embed: EmbedFn | None = None, use_embeddings: bool = True, embed_cache: Path | None = None,
            enrich_cache: Path | None = None,
            profile: str | None = None, max_tier1: int | None = None, max_site_jobs: int | None = None,
            max_embed_candidates: int | None = None) -> PipelineReport:
    now = now or datetime.now(timezone.utc)
    jobs_path = data_dir / "jobs_live.jsonl"
    previous, known_text = _previous_run(jobs_path)
    rates = rates if rates is not None else _optional_rates()
    skills = skills if skills is not None else _optional_skills()
    s0 = s0 or S0Rules()
    from jobcopilot.enrich import esco
    cache = EnrichCache(enrich_cache, make_context(rates, esco.DEFAULT_CACHE.name if skills is not None else ""),
                        today=now.date())
    timings: dict[str, float] = {}
    clock = time.monotonic
    t0 = clock()

    def lap(stage: str) -> None:
        nonlocal t0
        timings[stage] = timings.get(stage, 0.0) + clock() - t0
        # stderr and flushed: the report prints only at the end, so a run killed by a time
        # limit used to leave no trace of where it was (13 Oct 2026).
        print(f"{time.strftime('%H:%M:%S')} stage {stage} done in {clock() - t0:.0f}s "
              f"(total {sum(timings.values()):.0f}s){_memory_note()}", file=sys.stderr, flush=True)
        t0 = clock()

    def judge(fresh: list[Job]) -> None:  # S0 on fresh board jobs, so company pass counts and tiers are real
        for j in fresh:
            s0.apply(cache.enrich(j, rates=rates, skills=skills))

    health = runner.run(data_dir, now=now, fetch=fetch, sleep=sleep, use_feeds=use_feeds, judge=judge)
    report = PipelineReport(health)
    lap("collect")
    jobs = runner.load_jobs(jobs_path)
    # S0-dropped jobs arrive as minimal records (dropped by the judge pass this run, or kept from an
    # earlier run for a board not read now): they keep their verdict and skip every stage below.
    work = [j for j in jobs if not runner.is_dropped(j)]

    if rates is None:
        report.stage_notes.append("no config/fx_rates.yaml: salaries stay unconverted")
    if skills is None:
        report.stage_notes.append("no ESCO cache: skills left empty (python3 -m jobcopilot.enrich.esco)")
    for j in work:  # SmartRecruiters lists carry no text: reuse yesterday's before judging
        if j.ats == Ats.SMARTRECRUITERS.value and not j.description and j.id in known_text:
            j.description = known_text[j.id]
    del known_text
    lap("load")
    for j in work:
        cache.enrich(j, rates=rates, skills=skills)
    # Distinct texts enriched this run, by the judge pass (fresh board jobs) or here; a miss is a changed text.
    report.enriched = len(cache.used)
    report.enrich_cached = len(cache.used) - cache.misses
    lap("enrich")
    s0.apply_all(work)
    lap("s0")

    own_client = client is None
    client = client or httpx.Client(timeout=TIMEOUT, follow_redirects=True)
    try:
        refetched = _fill_descriptions(jobs, report, client, refetch)
    finally:
        if own_client:
            client.close()
    for j in refetched:  # the full text can show a language requirement the list did not
        s0.apply(cache.enrich(j, rates=rates, skills=skills))
    lap("refetch")
    report.s0_pass = sum(j.s0_pass for j in jobs)
    report.s0_drops = Counter(j.s0_reason.split(":", 1)[0] for j in jobs if not j.s0_pass)

    passing = [j for j in work if j.s0_pass]
    for j in work:   # a dropped job never reaches the site, so no verdict is spent on it
        if not j.s0_pass:
            j.visa = j.visa_reason = ""
    visa = visa or VisaEngine(today=now.date())
    visa.apply_all(passing, read_companies(data_dir / "companies.csv"))
    report.visa = Counter(j.visa for j in passing)
    lap("visa")

    live_ids = {j.id for j in jobs}
    history = [j for j in previous if j.id not in live_ids]  # closed since the last run
    counts = repost_counts(jobs, history)
    for j in jobs:
        j.repost_count = counts.get(j.id, 0)
    report.reposts = len(counts)
    cache.save()
    lap("reposts")

    text = profile if profile is not None else (config.CONFIG_DIR / "capability_profile.md").read_text(encoding="utf-8")
    pre = prerank(passing, text, now.date(), skills)
    report.prerank = len(pre)
    report.embed_cap = max_embed_candidates if max_embed_candidates is not None else max_embed_candidates_from_config()
    lap("prerank")

    if embed is None and use_embeddings:
        embed = load_embedder()
    if embed is None:
        report.stage_notes.append("S1 skipped: fastembed not installed (pip install -e \".[match]\"), "
                                  "scores are the pre-rank only")
        for j in jobs:
            j.s1_score = round(pre[j.id], 4) if j.id in pre else 0.0
    else:
        scorer = S1Scorer(text, embed, now.date(), EmbeddingCache(embed_cache) if embed_cache else None,
                          embed_seconds=S1_EMBED_SECONDS if embed_cache else None)
        report.s1_scored = scorer.score_all(jobs, pre, report.embed_cap)
        report.embed_candidates, report.s1_waiting = scorer.candidates, scorer.waiting
        if scorer.waiting:
            report.stage_notes.append(f"S1: {scorer.waiting} jobs wait for embedding (time budget); "
                                      "they keep the pre-rank score until a later run")
        if max_tier1 is None:
            max_tier1 = int(config.preferences()["freshness"].get("max_tier1_boards", 1500))
        companies = read_companies(data_dir / "companies.csv")
        report.tier1 = runner.assign_tiers(companies, jobs, max_tier1)
        write_companies(data_dir / "companies.csv", companies)

    lap("s1")
    runner.save_jobs(jobs_path, jobs)
    if max_site_jobs is None:
        max_site_jobs = publish.max_jobs_from_config()
    report.site_jobs = publish.write_site_jobs(data_dir, jobs, max_site_jobs)
    lap("save")
    report.stage_seconds = timings
    return report


def _previous_run(path: Path) -> tuple[list[Job], dict[str, str]]:
    """The last run's jobs as minimal records (repost history needs only their key fields; full copies of
    500,000 jobs next to this run's cost gigabytes on a 7 GB runner), and the SmartRecruiters texts by id."""
    previous: list[Job] = []
    known_text: dict[str, str] = {}
    if not path.exists():
        return previous, known_text
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            d = json.loads(line)
            if d.get("ats") == Ats.SMARTRECRUITERS.value and d.get("description"):
                known_text[d["id"]] = d["description"]
            previous.append(Job.from_dict({f: d[f] for f in runner.MINIMAL_FIELDS if f in d}))
    return previous, known_text


def _fill_descriptions(jobs: list[Job], report: PipelineReport, client: httpx.Client, refetch) -> list[Job]:
    """SmartRecruiters jobs that pass S0 and still have no text: fetch concurrently (per-host limit), capped per
    run; the stage stops after REFETCH_STOP_AFTER failures in a row. Returns the jobs that got text."""
    todo = []
    for j in jobs:
        if j.ats != Ats.SMARTRECRUITERS.value or j.description:
            continue
        if not j.s0_pass:
            report.descriptions_not_needed += 1
        else:
            todo.append(j)
    lock = threading.Lock()
    state = {"budget": MAX_REFETCH, "streak": 0, "in_flight": 0}
    deadline = time.monotonic() + REFETCH_SECONDS
    done: list[Job] = []

    def one(j: Job) -> None:
        with lock:  # an in-flight request may still fail, so it counts toward the stop limit
            if state["budget"] <= 0 or time.monotonic() >= deadline or state["streak"] + state["in_flight"] >= REFETCH_STOP_AFTER:
                report.descriptions_pending += 1
                return
            state["budget"] -= 1
            state["in_flight"] += 1
        try:
            text = refetch(j, client)
        except BoardError as exc:
            with lock:
                state["in_flight"] -= 1
                state["streak"] += 1
                report.descriptions_failed += 1
            log.warning("refetch %s: %s", j.id, exc)
            return
        with lock:
            state["in_flight"] -= 1
            state["streak"] = 0
            report.descriptions_refetched += 1
            j.description = text
            done.append(j)

    with ThreadPoolExecutor(max_workers=runner.PER_HOST) as pool:  # one host: api.smartrecruiters.com
        list(pool.map(one, todo))
    return done
