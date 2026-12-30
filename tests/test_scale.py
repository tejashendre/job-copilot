"""Slice 4.4 done-when: 500,000 synthetic jobs, every stage except collect under 10 minutes on CI hardware.

Marked `scale` (excluded from the default run; the CI workflow runs it as its own job). The run is a
steady-state one: yesterday's working file holds every job (S0 drops as minimal records), all 2,000 boards
are read again, and the real config, S0 rules, enrichment, visa engine, reposts and pre-rank run.
Two stand-ins, both outside what the bound measures:
- embeddings come from a hash function, not the model (the model's time is bounded separately by
  S1_EMBED_SECONDS and `s1.max_embed_candidates`);
- job texts repeat (CONTENTS distinct title/location/description combinations), so the cold
  enrichment of the judge pass, which runs inside collect, takes seconds instead of the ~7 ms of
  language detection per text. Every later stage still handles 500,000 distinct jobs.
Set JOBCOPILOT_SCALE_JOBS to try a smaller size locally.
"""

from __future__ import annotations

import os
try:
    import resource   # Unix only; peak memory is reported where it exists
except ImportError:
    resource = None
import zlib
from datetime import timedelta

import numpy as np
import pytest

from jobcopilot import pipeline
from jobcopilot.collect import runner
from jobcopilot.models import Company, Job, job_id
from jobcopilot.registry.store import write_companies
from test_pipeline import NOW

N = int(os.environ.get("JOBCOPILOT_SCALE_JOBS", "500000"))
PER_BOARD = 250
CONTENTS = 10_000
LIMIT_SECONDS = 600

PASS_TITLES = ["Partner Manager", "Account Manager", "Operations Analyst", "Research Analyst", "Project Manager",
               "Customer Success Manager", "Business Consultant", "Marketplace Specialist", "Data Analyst",
               "Program Coordinator", "Strategy Associate", "Product Operations Lead"]
CITIES = ["Berlin, Germany", "Amsterdam, Netherlands", "Paris, France", "London, United Kingdom", "Madrid, Spain",
          "Dublin, Ireland", "Remote - Europe", "New York, United States", "Warsaw, Poland", "Lisbon, Portugal"]
SENTENCES = [
    "You will onboard marketplace partners and resolve their catalogue, billing and contract cases.",
    "Own the research workflow for company profiles and decide which sources are reliable.",
    "Coordinate Legal, Finance and IT on partner escalations and present business reviews.",
    "Analyse partner KPIs in our BI tools and turn them into recommendations for leadership.",
    "Run forklift operations and stock counts across two warehouse shifts.",
    "Design scalable backend services in Go and Kubernetes with high test coverage.",
    "Support the sales team with pipeline reporting, CRM hygiene and quarterly planning.",
    "Lead customer onboarding calls and write help-centre articles for new features.",
    "Plan clinical trial logistics with hospitals and regulators across the region.",
    "Evaluate AI model outputs for accuracy and write clear feedback for trainers.",
    "Manage supplier contracts, invoices and compliance documentation.",
    "We offer a hybrid setup, a learning budget and 30 days of holiday.",
]


def _content(c: int) -> tuple[str, str, str, str]:
    """(title, location, description, expected S0 drop rule or "") for content number c. 44% are dropped,
    close to the measured share (run 38533375993: 103,656 of 185,032 live jobs passed S0)."""
    kind = c % 100
    rng = np.random.default_rng(c)
    picks = rng.choice(len(SENTENCES), size=30)   # ~2,500 characters, about a real posting
    description = " ".join(SENTENCES[k] for k in picks) + f" Reference {c}."
    if kind < 20:
        return "Senior Backend Engineer", CITIES[c % len(CITIES)], description, "engineering"
    if kind < 30:
        return "Marketing Intern", CITIES[c % len(CITIES)], description, "internship"
    if kind < 44:
        # India is a market since slice T.4 (18 Nov 2026); the Gulf states stay off (preferences.yaml)
        return PASS_TITLES[c % len(PASS_TITLES)], "Dubai, United Arab Emirates", description, "market"
    return PASS_TITLES[c % len(PASS_TITLES)], CITIES[c % len(CITIES)], description, ""


CONTENT = [_content(c) for c in range(CONTENTS)]


def _make(i: int, judged: bool) -> Job:
    title, location, description, drop = CONTENT[i % CONTENTS]
    board = f"b{i // PER_BOARD}"
    j = Job(id=job_id("greenhouse", board, str(i)), ats="greenhouse", board=board, external_id=str(i),
            company=f"Company {board}", title=title, url=f"https://boards.example.test/{board}/{i}",
            location_raw=location, description=description,
            first_seen=(NOW - timedelta(days=i % 30)).isoformat(), last_seen=(NOW - timedelta(days=1)).isoformat())
    if judged:   # yesterday's verdict, as the working file holds it
        j.s0_pass, j.s0_reason = not drop, (f"{drop}: synthetic" if drop else "")
    return j


def _embed(texts):
    out = np.empty((len(texts), 384), dtype=np.float32)
    for k, t in enumerate(texts):
        out[k] = np.random.default_rng(zlib.crc32(t.encode("utf-8"))).standard_normal(384)
    return out


@pytest.mark.scale
def test_500k_jobs_every_stage_but_collect_under_ten_minutes(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "MAX_WORKERS", 4)
    boards = (N + PER_BOARD - 1) // PER_BOARD
    write_companies(tmp_path / "companies.csv",
                    [Company(slug=f"greenhouse:b{b}", name=f"Company b{b}", ats="greenhouse", board=f"b{b}", tier=1)
                     for b in range(boards)])
    runner.save_jobs(tmp_path / "jobs_live.jsonl", [_make(i, judged=True) for i in range(N)])

    def fetch(ats, board, client):
        b = int(board[1:])
        return [_make(i, judged=False) for i in range(b * PER_BOARD, min(N, (b + 1) * PER_BOARD))]

    rep = pipeline.collect(tmp_path, now=NOW, fetch=fetch, sleep=lambda s: None, use_feeds=False, rates=None,
                           skills=None, embed=_embed, embed_cache=tmp_path / "embeddings.npz",
                           enrich_cache=tmp_path / "enrich.json")
    peak_gb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024 ** 2 if resource else float("nan")
    print("\n".join(rep.lines()) + f"\npeak memory {peak_gb:.1f} GB")

    expected_pass = sum(1 for i in range(N) if not CONTENT[i % CONTENTS][3])
    assert rep.health.jobs_live == N and rep.s0_pass == expected_pass
    assert set(rep.s0_drops) == {"engineering", "internship", "market"}
    assert rep.prerank == expected_pass and sum(rep.visa.values()) == expected_pass
    assert rep.embed_candidates == min(rep.embed_cap, expected_pass) and rep.s1_waiting == 0
    after_collect = sum(v for k, v in rep.stage_seconds.items() if k != "collect")
    assert after_collect < LIMIT_SECONDS, rep.stage_seconds


# ---------------------------------------------------------------- slice 4.5: memory budget

STORED = int(os.environ.get("JOBCOPILOT_MEMORY_JOBS", "600000"))
MEMORY_LIMIT_GB = 3.0


def _distinct(i: int, judged: bool) -> Job:
    """As _make, but every description is its own string, as parsed from a board's JSON: shared strings would
    hide the memory a real file costs. The distinct part comes after the stored 2,000 characters, so the
    enrichment cache still sees CONTENTS texts (the cold enrichment is not what this test measures)."""
    j = _make(i, judged)
    j.description = f"{j.description} {'x' * 200} Posting {i}."
    return j


def _memory_run(data_dir: str, n: int) -> tuple[list[str], float | None]:
    """One steady-state run over `n` stored jobs, in a fresh interpreter so that nothing else counts toward
    its peak: every board is read again (the worst case: a run normally reads tier 1 and a seventh of tier 2)."""
    from pathlib import Path

    tmp = Path(data_dir)
    boards = (n + PER_BOARD - 1) // PER_BOARD
    write_companies(tmp / "companies.csv",
                    [Company(slug=f"greenhouse:b{b}", name=f"Company b{b}", ats="greenhouse", board=f"b{b}", tier=1)
                     for b in range(boards)])
    order = sorted((job_id("greenhouse", f"b{i // PER_BOARD}", str(i)), i) for i in range(n))
    with open(tmp / "jobs_live.jsonl", "w", encoding="utf-8") as fh:   # streamed: the setup holds no job list
        for _, i in order:
            fh.write(runner.dumps(_distinct(i, judged=True)))
    del order
    runner.MAX_WORKERS = 4

    def fetch(ats, board, client):
        b = int(board[1:])
        return [_distinct(i, judged=False) for i in range(b * PER_BOARD, min(n, (b + 1) * PER_BOARD))]

    rep = pipeline.collect(tmp, now=NOW, fetch=fetch, sleep=lambda s: None, use_feeds=False, rates=None,
                           skills=None, embed=_embed, embed_cache=tmp / "embeddings.npz",
                           enrich_cache=tmp / "enrich.json")
    peak = rep.peak_memory_gb
    if peak is None and resource is not None:   # macOS reports bytes, Linux kilobytes; CI is Linux
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024 ** 2
    return rep.lines(), peak


@pytest.mark.scale
def test_600k_stored_jobs_peak_memory_under_3_gb(tmp_path):
    import multiprocessing

    with multiprocessing.get_context("spawn").Pool(1) as pool:
        lines, peak = pool.apply(_memory_run, (str(tmp_path), STORED))
    print("\n".join(lines) + f"\npeak memory {peak} GB")
    assert f"merge:    {STORED} seen, {STORED} live, 0 closed" in lines
    if peak is None:
        pytest.skip("this platform does not report peak memory")
    assert peak < MEMORY_LIMIT_GB
    stored = [len(line) for line in (tmp_path / "jobs_live.jsonl").open(encoding="utf-8")]
    assert len(stored) == STORED
