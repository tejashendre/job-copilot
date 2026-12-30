"""One `jobcopilot collect` run: boards and feeds (keyless and keyed) -> enrichment -> S0 -> SmartRecruiters
descriptions for S0 passers -> visa (S0 passers) -> reposts -> S0.5 pre-rank -> S1 -> tiers -> site file.

Work is bounded by what can reach the site, not by the size of the market (slice 4.4): an S0-dropped job is
stored as a minimal record (runner.MINIMAL_FIELDS) and is not enriched, judged or checked again until its
board is read; only the best `s1.max_embed_candidates` by pre-rank go to the embedding model.

The runner (collect/runner.py) fetches and merges; this module adds the stages that need the merged job
set and rewrites data/jobs_live.jsonl at the end (sorted by id; `s1_score` carries the rank), then
data/site_jobs.jsonl (the slim file that is published). Each stage reports a count.

Memory (slice 4.5): the working file (570,000 jobs on 26 Oct 2026) is never held in memory. It is streamed
three times: enrich, S0 and visa job by job into a work file, keeping only what later stages need (repost
key counts, pre-rank features); a read for the texts of the embedding candidates; and the final write with
S1 scores and repost counts, which also gathers the site set and each board's best score for the tiers.
"""

from __future__ import annotations

import heapq
import json
import logging
import os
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
from jobcopilot.collect.ats import workday
from jobcopilot.enrich.descriptions import REFETCH_ATS, refetch_description
from jobcopilot.enrich.reposts import signature
from jobcopilot.match import S0Rules, S1Scorer, forms, learn, load_embedder
from jobcopilot.match.prerank import PreRank, max_embed_candidates_from_config
from jobcopilot.match.s1 import EmbeddingCache, EmbedFn, duties_text, freshness, scaled_prerank
from jobcopilot.models import Ats, Job, RunHealth
from jobcopilot.registry.store import read_companies, write_companies
from jobcopilot.visa import VisaEngine, by_company_slug

log = logging.getLogger(__name__)

MAX_REFETCH = 6000  # SmartRecruiters posting requests per run; the rest wait for the next run
REFETCH_SECONDS = 900  # time budget of the refetch stage, so a backlog drains over runs without stretching one
S1_EMBED_SECONDS = 1200  # new S1 vectors per run (the model embeds ~16 texts/s on a laptop); newest jobs first
LOW_RANK = "low_rank: none of the desired work and outside the best pre-ranked jobs kept in full"


def keep_families_from_config() -> bool:
    """freshness.keep_families: a live S0-pass job with a primary family (F1 to F9) or REVIEW is never self-pruned."""
    return bool((config.preferences().get("freshness") or {}).get("keep_families", True))


def keep_ranked_from_config() -> int:
    """freshness.keep_ranked: S0-pass jobs kept in full whatever their fit, best pre-rank first. 0 = keep all."""
    return int((config.preferences().get("freshness") or {}).get("keep_ranked") or 0)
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
    learn: str = ""            # what the labels and decisions taught the ranking (match/learn.py)
    learn_boosted: int = 0
    learn_demoted: int = 0
    knockouts: int = 0         # jobs whose form asks a work-authorisation question (visa capped at CHECK)
    families: Counter = field(default_factory=Counter)   # live S0-pass jobs by primary family (slice F.2)
    family_kept: int = 0       # jobs self-pruning would have dropped but their family kept (slice F.2)
    family_repeats: int = 0    # jobs whose posting text was already classified in this run (reposts)
    peak_memory_gb: float | None = None   # where Linux reports it (GitHub runners)
    stage_notes: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        h = self.health
        feeds = [reason for reason in h.skipped if not reason.startswith("workday:")]
        deferred = len(h.skipped) - len(feeds)
        workday_stats = h.per_ats.get("workday", {})
        out = [
            f"boards:   {h.boards_ok} ok, {len(h.boards_failed)} failed",
            f"feeds:    {h.per_ats.get('feed', {}).get('ok', 0)} ok, {h.per_ats.get('feed', {}).get('failed', 0)} failed, "
            f"{h.per_ats.get('feed', {}).get('jobs', 0)} jobs",
            f"skipped:  {len(feeds)} keyed feeds" + (f" ({'; '.join(feeds)})" if feeds else ""),
            f"workday:  {workday_stats.get('ok', 0)} ok, {workday_stats.get('failed', 0)} failed, "
            f"{deferred} deferred, {workday_stats.get('jobs', 0)} jobs",
            f"merge:    {h.jobs_seen} seen, {h.jobs_live} live, {h.jobs_closed} closed",
            f"enrich:   {self.enriched} jobs, {self.enriched - self.enrich_cached} enriched, {self.enrich_cached} from cache",
            f"s0:       {self.s0_pass} pass, {sum(self.s0_drops.values())} dropped"
            + (f" ({', '.join(f'{k} {n}' for k, n in sorted(self.s0_drops.items()))})" if self.s0_drops else ""),
            f"descriptions: {self.descriptions_refetched} refetched, {self.descriptions_failed} failed, "
            f"{self.descriptions_pending} pending, {self.descriptions_not_needed} not needed (S0 drop)",
            "visa:     " + ", ".join(f"{v} {self.visa.get(v, 0)}" for v in ("OPEN", "CHECK", "CLOSED"))
            + f" (S0 pass only; {self.knockouts} with a knockout question on the form)",
            f"reposts:  {self.reposts} jobs flagged",
            f"prerank:  {self.prerank} S0-pass jobs ranked, top {self.embed_candidates} sent to S1 "
            f"(s1.max_embed_candidates {self.embed_cap})",
            f"s1:       {self.s1_scored} scored by embeddings, {self.prerank - self.s1_scored} keep the pre-rank score "
            f"({self.s1_waiting} of them wait for embedding)",
            f"learn:    {self.learn or 'off'}; {self.learn_boosted} jobs ranked higher, {self.learn_demoted} lower",
            "tiers:    " + (f"{self.tier1} boards tier 1" if self.tier1 is not None else "unchanged (no S1 scores)"),
            f"site:     {self.site_jobs} jobs in {publish.SITE_FILE}",
            "families: " + (", ".join(f"{k} {n}" for k, n in sorted(self.families.items())) or "none")
            + f" (live S0 pass; {self.family_kept} kept from self-pruning by their family; "
            f"{self.family_repeats} repeated texts classified once)",
        ]
        if self.peak_memory_gb is not None:
            out.append(f"memory:   peak {self.peak_memory_gb:.1f} GB")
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


def _memory_gb() -> dict[str, float]:
    """Current (VmRSS) and peak (VmHWM) memory of this process in GB, where Linux reports it (GitHub runners)."""
    try:
        with open("/proc/self/status", encoding="ascii") as fh:
            fields = dict(line.split(":", 1) for line in fh if line.startswith(("VmRSS", "VmHWM")))
    except OSError:
        return {}
    return {k: int(v.split()[0]) / 1024 ** 2 for k, v in fields.items()}


def _memory_note() -> str:
    """Runs were killed for running out of memory (exit code 137, Oct 2026) with no trace of the peak."""
    gb = _memory_gb()
    return f", memory {gb.get('VmRSS', 0):.1f} GB (peak {gb.get('VmHWM', 0):.1f} GB)" if gb else ""


def collect(data_dir: Path, *, now: datetime | None = None, fetch: runner.FetchFn | None = None,
            client: httpx.Client | None = None, rates: dict[str, float] | None = None, skills=None,
            use_feeds: bool = True, refetch: Callable[[Job, httpx.Client | None], str] = refetch_description,
            sleep: Callable[[float], None] = runner.time.sleep, s0: S0Rules | None = None,
            visa: VisaEngine | None = None, embed: EmbedFn | None = None, use_embeddings: bool = True, embed_cache: Path | None = None,
            enrich_cache: Path | None = None,
            profile: str | None = None, max_tier1: int | None = None, max_site_jobs: int | None = None,
            max_embed_candidates: int | None = None, learned: learn.Learned | None = None,
            keep_ranked: int | None = None) -> PipelineReport:
    now = now or datetime.now(timezone.utc)
    jobs_path = data_dir / "jobs_live.jsonl"
    work_path = data_dir / "jobs_work.tmp"
    rates = rates if rates is not None else _optional_rates()
    skills = skills if skills is not None else _optional_skills()
    s0 = s0 or S0Rules(today=now.date())
    if learned is None:   # labels and decisions are the site's files; the collector only reads them
        from jobcopilot.site import store
        learned = learn.load(store.labels_path(), store.events_path(), data_dir / publish.SITE_FILE)
    visa = visa or VisaEngine(today=now.date())
    from jobcopilot.enrich import esco
    # The visa engine's posting phrases are found with the enrichment, on the full fetched text (slice 4.5).
    cache = EnrichCache(enrich_cache, make_context(rates, esco.DEFAULT_CACHE.name if skills is not None else "",
                                                   visa.signals_id()),
                        today=now.date(), extra=visa.posting_signals)
    text = profile if profile is not None else (config.CONFIG_DIR / "capability_profile.md").read_text(encoding="utf-8")
    timings: dict[str, float] = {}
    clock = time.monotonic
    t0 = clock()

    def lap(stage: str, inside: Counter | None = None) -> None:
        """Close a stage; `inside` holds seconds spent within it on named sub-stages, reported under their names."""
        nonlocal t0
        elapsed = clock() - t0
        for k, v in (inside or {}).items():
            timings[k] = timings.get(k, 0.0) + v
        timings[stage] = timings.get(stage, 0.0) + elapsed - sum((inside or {}).values())
        # stderr and flushed: the report prints only at the end, so a run killed by a time
        # limit used to leave no trace of where it was (13 Oct 2026).
        label = "+".join([stage, *(inside or {})])
        print(f"{time.strftime('%H:%M:%S')} stage {label} done in {elapsed:.0f}s "
              f"(total {sum(timings.values()):.0f}s){_memory_note()}", file=sys.stderr, flush=True)
        t0 = clock()

    def judge(fresh: list[Job]) -> None:  # S0 on fresh jobs, so company pass counts and tiers are real
        for j in fresh:                   # enriched on the full text, before the working file cuts it
            s0.apply(cache.enrich(j, rates=rates, skills=skills))

    reposts: Counter = Counter()   # repost signature -> jobs with it: live ones and those closed this run
    health = runner.run(data_dir, now=now, fetch=fetch, sleep=sleep, use_feeds=use_feeds, judge=judge,
                        gone=lambda j: reposts.update((signature(j),)))
    report = PipelineReport(health)
    lap("collect")
    if rates is None:
        report.stage_notes.append("no config/fx_rates.yaml: salaries stay unconverted")
    if skills is None:
        report.stage_notes.append("no ESCO cache: skills left empty (python3 -m jobcopilot.enrich.esco)")

    companies = by_company_slug(read_companies(data_dir / "companies.csv"))
    ranker = PreRank(text, now.date(), skills)
    spent: Counter = Counter()   # seconds on the per-job stages inside a pass, reported under their own names
    parts = ("enrich", "s0", "visa", "prerank")
    moved: dict[str, float] = {}   # job id -> learned change to its score, only where there is one
    held: list[Job] = []   # SmartRecruiters and Workday jobs that pass S0 without text: they wait for the refetch

    def finish(j: Job) -> None:  # the stages after S0, for one job
        t = clock()
        if j.s0_pass:
            visa.apply(j, companies.get(f"{j.ats}:{j.board}".lower()), cache.found(j))
            t1 = clock()
            ranker.add(j)
            d = learned.delta(j)
            if d:
                moved[j.id] = d
            spent["visa"] += t1 - t
            spent["prerank"] += clock() - t1
        else:   # a dropped job never reaches the site, so no verdict is spent on it
            j.visa = j.visa_reason = ""
        reposts[signature(j)] += 1

    try:
        with open(jobs_path, encoding="utf-8") as src, open(work_path, "w", encoding="utf-8") as out:
            for line in src:
                if not line.strip():
                    continue
                j = Job.from_dict(json.loads(line))
                if runner.is_dropped(j):
                    # An S0 drop is a minimal record (dropped by the judge pass this run, or kept from an
                    # earlier run for a board not read now): it keeps its verdict and skips every stage below.
                    reposts[signature(j)] += 1
                    if j.ats in REFETCH_ATS:
                        report.descriptions_not_needed += 1
                    out.write(line)
                    continue
                t = clock()
                cache.enrich(j, rates=rates, skills=skills)
                t1 = clock()
                s0.apply(j)
                spent["enrich"] += t1 - t
                spent["s0"] += clock() - t1
                if j.ats in REFETCH_ATS and not j.description:
                    if j.s0_pass:
                        held.append(j)
                        continue
                    report.descriptions_not_needed += 1
                finish(j)
                out.write(runner.dumps(j))
        lap("load", Counter({k: spent[k] for k in parts}))
        spent.clear()

        own_client = client is None
        client = client or httpx.Client(timeout=TIMEOUT, follow_redirects=True,
                                       event_hooks=workday.RequestPacer().hooks())
        try:
            refetched = _fill_descriptions(held, report, client, refetch)
        finally:
            if own_client:
                client.close()
        for j in refetched:  # the full text can show a language requirement the list did not
            s0.apply(cache.enrich(j, rates=rates, skills=skills))
        for j in held:
            finish(j)
        # Distinct texts enriched this run, by the judge pass (fresh jobs) or here; a miss is a changed text.
        report.enriched = len(cache.used)
        report.enrich_cached = len(cache.used) - cache.misses
        cache.close()   # saved and freed before the model loads
        lap("refetch", Counter({k: spent[k] for k in parts}))

        pre = ranker.scores()
        del ranker
        for i, d in moved.items():   # a liked role reaches the embedding candidates, a disliked one leaves them
            pre[i] = max(0.0, min(1.0, pre[i] + d))
        report.learn, report.learn_boosted, report.learn_demoted = learned.summary(), learned.boosted, learned.demoted
        report.prerank = len(pre)
        report.embed_cap = max_embed_candidates if max_embed_candidates is not None else max_embed_candidates_from_config()
        lap("prerank")

        s1: dict[str, float] = {}
        floor = 1.0
        if embed is None and use_embeddings:
            embed = load_embedder()
        if embed is None:
            report.stage_notes.append("S1 skipped: fastembed not installed (pip install -e \".[match]\"), "
                                      "scores are the pre-rank only")
        else:
            scorer = S1Scorer(text, embed, now.date(), EmbeddingCache(embed_cache) if embed_cache else None,
                              embed_seconds=S1_EMBED_SECONDS if embed_cache else None)
            chosen = heapq.nsmallest(report.embed_cap, pre, key=lambda i: (-pre[i], i))   # best pre-rank first
            rank = {i: n for n, i in enumerate(chosen)}
            found = [(j.first_seen or "", rank[j.id], j.id, duties_text(j), freshness(j, now.date()))
                     for j in _stream(work_path, held) if j.id in rank]
            found.sort(key=lambda c: c[1])
            found.sort(key=lambda c: c[0], reverse=True)   # newest first: under the time budget, today's jobs go first
            s1, floor = scorer.score_candidates([c[2:] for c in found])
            report.s1_scored, report.embed_candidates, report.s1_waiting = len(s1), len(found), scorer.waiting
            if scorer.waiting:
                report.stage_notes.append(f"S1: {scorer.waiting} jobs wait for embedding (time budget); "
                                          "they keep the pre-rank score until a later run")
            del found, rank, chosen
        lap("s1")

        from jobcopilot.shortlist.build import fit_scorer
        from jobcopilot.shortlist.watchlist import Watch
        fit = fit_scorer()
        watch = Watch(fit.watch)
        if max_site_jobs is None:
            site = publish.SiteSet(publish.max_jobs_from_config(), min_fit=fit.minimum, **publish.reserves_from_config())
        else:   # an explicit size (tests, small runs) publishes exactly that many
            site = publish.SiteSet(max_site_jobs)
        asked = forms.load_rows(data_dir / "forms.jsonl")   # forms read by the S2 run (jobcopilot triage)
        best: dict[tuple[str, str], float] = {}
        keep_ranked = keep_ranked if keep_ranked is not None else keep_ranked_from_config()
        keep_cut = None   # the pre-rank score of the last job kept whatever its fit; None = nothing is pruned
        if 0 < keep_ranked < len(pre):
            keep_cut = heapq.nlargest(keep_ranked, pre.values())[-1]
        from jobcopilot.site import store as site_store   # the owner's own choices are never pruned
        protected = {i for i, d in site_store.latest_decisions(site_store.read_events(site_store.events_path())).items()
                     if d in ("applied", "saved")}
        protected |= {i for i, row in site_store.read_labels(site_store.labels_path()).items() if row["label"] != "no"}
        from jobcopilot.match import families as fam_mod   # slice F.2: a job of a family is not pruned before it is seen
        keep_families = keep_families_from_config()
        kept_codes = set(fam_mod.rules().families) | {fam_mod.REVIEW}
        family_of = fam_mod.Memo()
        tmp = jobs_path.with_suffix(jobs_path.suffix + ".tmp")
        with open(tmp, "w", encoding="utf-8") as out:
            for j in _stream(work_path, held):
                others = reposts[signature(j)] - 1   # distinct other ids: live ids and closed ids never overlap
                report.reposts += others > 0
                family = ""
                if j.s0_pass and j.status == "live":
                    family = family_of.primary(j.title, j.description, seniority=j.seniority, years=j.years_asked)
                if (j.s0_pass and keep_cut is not None and j.id not in s1 and j.id not in protected
                        and pre.get(j.id, 0.0) < keep_cut and (j.status != "live" or fit(j.title, j.description) == 0)):
                    if keep_families and family in kept_codes:
                        report.family_kept += 1
                    else:
                        # Self-pruning: none of the desired work, no job family, and outside the best `keep_ranked`
                        # by pre-rank, so it cannot reach the site. From here it is an S0 drop: a minimal record
                        # (absent = closed and repost detection still work), judged afresh when its board is next read.
                        family = ""
                        j.s0_pass, j.s0_reason = False, LOW_RANK
                        j.visa = j.visa_reason = ""
                if j.s0_pass:
                    j.repost_count = others
                    if embed is None:
                        j.s1_score = round(pre.get(j.id, 0.0), 4)
                    else:
                        # the floor is the lowest embedded score before learning, so a demoted embedded job
                        # can fall below the jobs ranked by pre-rank only
                        j.s1_score = (max(0.0, round(s1[j.id] + moved.get(j.id, 0.0), 4)) if j.id in s1
                                      else scaled_prerank(pre.get(j.id, 0.0), floor))
                    if j.id in asked:   # the visa engine wrote a fresh verdict above; the form caps it again
                        forms.apply_knockout(j, asked[j.id])
                        report.knockouts += bool(j.knockout_question)
                    report.s0_pass += 1
                    report.visa[j.visa] += 1
                    # desired work, for every market: the shortlist views and the watchlist read this
                    j.fit_score = fit(j.title, j.description) if j.status == "live" else 0.0
                    watch.add(j)
                    if family:
                        report.families[family] += 1
                else:
                    j.repost_count, j.s1_score, j.fit_score = others, 0.0, 0.0
                    report.s0_drops[j.s0_reason.split(":", 1)[0]] += 1
                runner.note_best(best, j)
                site.add(j, family if family in kept_codes else "")   # NONE and OUT get no reserve
                out.write(runner.dumps(j))
        os.replace(tmp, jobs_path)
        report.family_repeats = family_of.repeats
        if embed is not None:   # tiers need S1 scores
            if max_tier1 is None:
                max_tier1 = int(config.preferences()["freshness"].get("max_tier1_boards", 1500))
            all_companies = read_companies(data_dir / "companies.csv")
            watched = watch.top(int((config.preferences().get("watchlist") or {}).get("max_boards", 0)))
            report.tier1 = runner.assign_tiers(all_companies, (), max_tier1, best=best, watch=watched)
            write_companies(data_dir / "companies.csv", all_companies)
        report.site_jobs = site.write(data_dir)
        if site.held_back:
            report.stage_notes.append(site.held_back)
        remembered = watch.save(data_dir, now.date().isoformat())
        report.stage_notes.append(f"fit: {len(site.picked_fit)} in the fit list, {len(site.picked_europe)} in the Europe "
                                  f"reserve ({site.europe_seen} Europe-view jobs seen), {len(site.picked_india)} in the India reserve "
                                  f"({site.india_seen} India jobs seen); watchlist: {len(watch.now)} "
                                  f"employers with a matching job now, {remembered} remembered")
        lap("save")
    finally:
        work_path.unlink(missing_ok=True)
    report.stage_seconds = timings
    report.peak_memory_gb = _memory_gb().get("VmHWM")
    return report


def _stream(work_path: Path, held: list[Job]):
    """The work file's jobs and the held SmartRecruiters jobs, together in id order (both are sorted)."""
    return heapq.merge(runner.iter_jobs(work_path), held, key=lambda j: j.id)


def _fill_descriptions(todo: list[Job], report: PipelineReport, client: httpx.Client, refetch) -> list[Job]:
    """SmartRecruiters and Workday jobs that pass S0 and still have no text (`todo`): fetch concurrently (per-host limit),
    capped per run; the stage stops after REFETCH_STOP_AFTER failures in a row. Returns the jobs that got text."""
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
