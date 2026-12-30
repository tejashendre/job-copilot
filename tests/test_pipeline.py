"""Pipeline wiring (slice 1.10): feeds as boards, expiry, SmartRecruiters refetch, enrichment, reposts."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from jobcopilot import pipeline
from jobcopilot.collect import runner
from jobcopilot.collect.common import BoardError
from jobcopilot.models import Company, Job, job_id
from jobcopilot.registry.store import read_companies, write_companies

NOW = datetime(2026, 10, 13, 6, 0, tzinfo=timezone.utc)
RATES = {"EUR": 1.0, "USD": 1.25}


def _job(ats, board, ext, **kw):
    kw.setdefault("title", f"Job {ext}")
    kw.setdefault("company", board)
    return Job(id=job_id(ats, board, ext), ats=ats, board=board, external_id=ext,
               url=f"https://example.test/{board}/{ext}", **kw)


def _co(board, ats="greenhouse"):
    return Company(slug=f"{ats}:{board}", name=f"{board.title()} Inc", ats=ats, board=board, tier=1)


def _fake(boards):
    def fetch(ats, board, client):
        out = boards[(ats, board)]
        if isinstance(out, Exception):
            raise out
        return [Job.from_dict(j.to_dict()) for j in out]
    return fetch


@pytest.fixture
def feeds(monkeypatch):
    monkeypatch.setattr("jobcopilot.collect.feeds.FEEDS", {"remotive": lambda client=None: [], "jobicy": lambda client=None: []})
    monkeypatch.setattr("jobcopilot.collect.feeds.KEYED_FEEDS", {})


def _collect(tmp_path, boards, **kw):
    kw.setdefault("rates", RATES)
    kw.setdefault("skills", None)
    kw.setdefault("use_embeddings", False)  # S1 with a stub embedder: test_s1_scores_rank_passing_jobs
    kw.setdefault("client", httpx.Client())
    return pipeline.collect(tmp_path, now=NOW, fetch=_fake(boards), sleep=lambda s: None, **kw)


def test_feed_jobs_flow_through_and_report_counts(tmp_path, feeds):
    write_companies(tmp_path / "companies.csv", [_co("acme")])
    boards = {("greenhouse", "acme"): [_job("greenhouse", "acme", "1", description="Remote engineer, salary 50000 USD per year")],
              ("feed", "remotive"): [_job("feed", "remotive", "r1", company="Remote Co", description="Hello")],
              ("feed", "jobicy"): []}
    rep = _collect(tmp_path, boards)
    live = runner.load_jobs(tmp_path / "jobs_live.jsonl")
    assert {j.ats for j in live} == {"greenhouse", "feed"}
    feed_job = next(j for j in live if j.ats == "feed")
    assert feed_job.company == "Remote Co"  # a feed job keeps its own company name
    assert rep.health.per_ats["feed"] == {"ok": 2, "failed": 0, "jobs": 1}
    assert rep.enriched == 2
    text = "\n".join(rep.lines())
    assert "feeds:    2 ok, 0 failed, 1 jobs" in text and "merge:    2 seen, 2 live, 0 closed" in text
    # feed pseudo-boards never reach companies.csv
    assert [c.slug for c in read_companies(tmp_path / "companies.csv")] == ["greenhouse:acme"]


def test_feed_job_absent_is_kept_until_it_expires(tmp_path, feeds):
    write_companies(tmp_path / "companies.csv", [])
    old = _job("feed", "remotive", "old", first_seen="2026-10-01T00:00:00+00:00", last_seen="2026-10-10T00:00:00+00:00")
    stale = _job("feed", "remotive", "stale", first_seen="2026-09-01T00:00:00+00:00", last_seen="2026-10-05T00:00:00+00:00")
    runner.save_jobs(tmp_path / "jobs_live.jsonl", [old, stale])
    rep = _collect(tmp_path, {("feed", "remotive"): [], ("feed", "jobicy"): []})
    assert [j.external_id for j in runner.load_jobs(tmp_path / "jobs_live.jsonl")] == ["old"]  # 3 days kept
    assert rep.health.jobs_closed == 1  # 8 days unseen: expired


def test_failed_feed_keeps_jobs_and_is_reported(tmp_path, feeds):
    write_companies(tmp_path / "companies.csv", [])
    old = _job("feed", "remotive", "old", first_seen="2026-10-12T00:00:00+00:00", last_seen="2026-10-12T00:00:00+00:00")
    runner.save_jobs(tmp_path / "jobs_live.jsonl", [old])
    rep = _collect(tmp_path, {("feed", "remotive"): BoardError("boom", retryable=False), ("feed", "jobicy"): []})
    assert len(runner.load_jobs(tmp_path / "jobs_live.jsonl")) == 1
    assert rep.health.per_ats["feed"]["failed"] == 1 and any("feed:remotive" in f for f in rep.health.boards_failed)


def test_smartrecruiters_refetch_reuse_failure_and_cap(tmp_path, feeds, monkeypatch):
    write_companies(tmp_path / "companies.csv", [_co("sr", "smartrecruiters")])
    known = _job("smartrecruiters", "sr", "1", description="Known text from yesterday")
    runner.save_jobs(tmp_path / "jobs_live.jsonl", [known])
    fresh = [_job("smartrecruiters", "sr", str(i)) for i in range(1, 5)]  # list endpoint: no descriptions
    calls = []

    def refetch(job, client):
        calls.append(job.external_id)
        if job.external_id == "3":
            raise BoardError("posting gone", retryable=False)
        return f"Full text {job.external_id}"

    monkeypatch.setattr(pipeline, "MAX_REFETCH", 2)
    rep = _collect(tmp_path, {("smartrecruiters", "sr"): fresh, ("feed", "remotive"): [], ("feed", "jobicy"): []},
                   refetch=refetch)
    by_ext = {j.external_id: j for j in runner.load_jobs(tmp_path / "jobs_live.jsonl")}
    assert by_ext["1"].description == "Known text from yesterday"  # reused, no request
    assert len(calls) == 2 and "1" not in calls                     # capped at 2 requests (order follows job id)
    assert rep.descriptions_refetched + rep.descriptions_failed == 2 and rep.descriptions_pending == 1
    assert all(by_ext[c].description in ("", f"Full text {c}") for c in calls)
    assert rep.descriptions_failed == (1 if "3" in calls else 0)


def test_enrichment_and_repost_counts_on_live_jobs(tmp_path, feeds):
    write_companies(tmp_path / "companies.csv", [_co("acme")])
    gone = _job("greenhouse", "acme", "old", title="Partner Manager", location_raw="Berlin, Germany", company="Acme Inc")
    runner.save_jobs(tmp_path / "jobs_live.jsonl", [gone])  # closed in this run: becomes repost history
    a = _job("greenhouse", "acme", "new", title="Senior Partner Manager", location_raw="Berlin, Germany",
             description="Great role in Berlin. 5+ years of experience required. Salary 60000 USD per year.")
    b = _job("greenhouse", "acme", "new2", title="Partner Manager", location_raw="Berlin, Germany")
    rep = _collect(tmp_path, {("greenhouse", "acme"): [a, b], ("feed", "remotive"): [], ("feed", "jobicy"): []})
    by_ext = {j.external_id: j for j in runner.load_jobs(tmp_path / "jobs_live.jsonl")}
    assert by_ext["new"].seniority == "senior" and by_ext["new"].country == "DE"
    assert by_ext["new"].years_asked == 5 and by_ext["new"].salary_eur_year == pytest.approx(48000)
    assert by_ext["new2"].repost_count == 1 and by_ext["new"].repost_count == 0  # new2 repeats the closed "old"
    assert rep.reposts == 1


def test_one_registry_io_module():
    assert not hasattr(runner, "load_companies") and not hasattr(runner, "save_companies")


def test_refetch_stops_after_consecutive_failures(tmp_path, feeds, monkeypatch):
    write_companies(tmp_path / "companies.csv", [_co("sr", "smartrecruiters")])
    fresh = [_job("smartrecruiters", "sr", str(i)) for i in range(8)]
    calls = []

    def refetch(job, client):
        calls.append(job.id)
        raise BoardError("HTTP 500", retryable=True)

    monkeypatch.setattr(pipeline, "REFETCH_STOP_AFTER", 3)
    rep = _collect(tmp_path, {("smartrecruiters", "sr"): fresh, ("feed", "remotive"): [], ("feed", "jobicy"): []},
                   refetch=refetch)
    assert len(calls) == 3 and rep.descriptions_failed == 3 and rep.descriptions_pending == 5


# ---------------------------------------------------------------- slice 1.9: keyed feeds, S0, visa, S1

def test_keyed_feed_without_key_is_skipped_not_failed(tmp_path, feeds, monkeypatch):
    from jobcopilot.collect.feeds import MissingKey

    monkeypatch.setattr("jobcopilot.collect.feeds.KEYED_FEEDS", {"reed": None, "nav_no": None})
    write_companies(tmp_path / "companies.csv", [])
    boards = {("feed", "remotive"): [], ("feed", "jobicy"): [],
              ("feed", "reed"): MissingKey("reed", ["REED_API_KEY"]),
              ("feed", "nav_no"): [_job("feed", "nav_no", "n1", location_raw="Oslo, Norway")]}
    rep = _collect(tmp_path, boards)
    assert rep.health.skipped == ["reed: missing REED_API_KEY"]
    assert rep.health.boards_failed == [] and rep.health.per_ats["feed"]["ok"] == 3
    assert [j.board for j in runner.load_jobs(tmp_path / "jobs_live.jsonl")] == ["nav_no"]
    assert "skipped:  1 keyed feeds (reed: missing REED_API_KEY)" in rep.lines()
    import json
    assert json.loads((tmp_path / "run_health.json").read_text())["skipped"] == ["reed: missing REED_API_KEY"]


def test_refetch_only_for_jobs_that_pass_s0(tmp_path, feeds):
    write_companies(tmp_path / "companies.csv", [_co("sr", "smartrecruiters")])
    fresh = [_job("smartrecruiters", "sr", "keep", title="Partner Manager", location_raw="Berlin, Germany"),
             _job("smartrecruiters", "sr", "intern", title="Marketing Intern", location_raw="Berlin, Germany"),
             _job("smartrecruiters", "sr", "dev", title="Senior Backend Engineer", location_raw="Berlin, Germany"),
             _job("smartrecruiters", "sr", "de", title="Account Manager", location_raw="Munich, Germany")]
    calls = []

    def refetch(job, client):
        calls.append(job.external_id)
        if job.external_id == "de":  # the full text shows a language requirement the list did not
            return "Fließend Deutsch (C1) wird vorausgesetzt. Fluent German is required."
        return "Onboard partners. 5+ years of experience and a STEM degree required."

    rep = _collect(tmp_path, {("smartrecruiters", "sr"): fresh, ("feed", "remotive"): [], ("feed", "jobicy"): []},
                   refetch=refetch)
    assert sorted(calls) == ["de", "keep"]
    assert rep.descriptions_refetched == 2 and rep.descriptions_not_needed == 2
    by_ext = {j.external_id: j for j in runner.load_jobs(tmp_path / "jobs_live.jsonl")}
    assert by_ext["keep"].s0_pass and by_ext["keep"].years_asked == 5          # soft requirement: kept
    assert by_ext["de"].s0_reason == "language: de required at fluent level"    # judged again on the full text
    assert by_ext["intern"].s0_reason.startswith("internship:") and by_ext["dev"].s0_reason.startswith("engineering:")
    assert rep.s0_pass == 1 and rep.s0_drops == {"internship": 1, "engineering": 1, "language": 1}


def test_refetch_is_concurrent_within_the_per_host_limit(tmp_path, feeds):
    import threading
    import time

    write_companies(tmp_path / "companies.csv", [_co("sr", "smartrecruiters")])
    fresh = [_job("smartrecruiters", "sr", str(i), title="Partner Manager") for i in range(8)]
    lock, state = threading.Lock(), {"now": 0, "max": 0}

    def refetch(job, client):
        with lock:
            state["now"] += 1
            state["max"] = max(state["max"], state["now"])
        time.sleep(0.02)
        with lock:
            state["now"] -= 1
        return "text"

    rep = _collect(tmp_path, {("smartrecruiters", "sr"): fresh, ("feed", "remotive"): [], ("feed", "jobicy"): []},
                   refetch=refetch)
    assert rep.descriptions_refetched == 8
    assert state["max"] == runner.PER_HOST


def test_visa_s0_and_s1_are_written_and_company_pass_counts_are_real(tmp_path, feeds):
    write_companies(tmp_path / "companies.csv", [_co("acme"), _co("devshop")])
    fit = _job("greenhouse", "acme", "fit", title="Partner Onboarding Manager", location_raw="Amsterdam, Netherlands",
               description="Onboard customer partners. 5+ years of experience required.")
    far = _job("greenhouse", "acme", "far", title="Operations Analyst", location_raw="Amsterdam, Netherlands",
               description="Kubernetes backend code reviews.")
    dev = _job("greenhouse", "devshop", "dev", title="Software Engineer", location_raw="Berlin, Germany")

    def embed(texts):
        words = (("partner", "onboard", "customer"), ("kubernetes", "backend", "code"))
        return [[1.0 + sum(t.lower().count(w) for w in ws) * 5 for ws in words] for t in texts]

    rep = _collect(tmp_path, {("greenhouse", "acme"): [fit, far], ("greenhouse", "devshop"): [dev],
                              ("feed", "remotive"): [], ("feed", "jobicy"): []},
                   embed=embed, profile="# P\n\n## Proven\n\n- Partner onboarding for customers.\n")
    by_ext = {j.external_id: j for j in runner.load_jobs(tmp_path / "jobs_live.jsonl")}
    assert all(by_ext[e].visa in ("OPEN", "CHECK", "CLOSED") and by_ext[e].visa_reason for e in ("fit", "far"))
    assert by_ext["dev"].visa == "" and by_ext["dev"].visa_reason == ""   # slice 4.4: visa on S0 pass only
    assert by_ext["fit"].s1_score > by_ext["far"].s1_score > 0 and by_ext["dev"].s1_score == 0.0
    assert rep.s1_scored == 2 and sum(rep.visa.values()) == 2
    cos = {c.board: c for c in read_companies(tmp_path / "companies.csv")}
    assert cos["acme"].last_pass_count == 2 and cos["devshop"].last_pass_count == 0
    text = "\n".join(rep.lines())
    assert "s0:       2 pass, 1 dropped (engineering 1)" in text and "s1:       2 scored" in text
    # Tiers re-ranked by best S1 (acme is the top quarter of one scored board); the slim site file is written.
    assert (cos["acme"].tier, cos["devshop"].tier, rep.tier1) == (1, 2, 1)
    site = [j.external_id for j in runner.load_jobs(tmp_path / "site_jobs.jsonl")]
    expected = [j.external_id for j in sorted(by_ext.values(), key=lambda j: -j.s1_score)
                if j.s0_pass and j.visa != "CLOSED"]
    assert sorted(site) == sorted(expected) and "tiers:    1 boards tier 1" in text


def test_s1_is_skipped_with_a_note_when_fastembed_is_missing(tmp_path, feeds, monkeypatch):
    monkeypatch.setattr(pipeline, "load_embedder", lambda: None)
    write_companies(tmp_path / "companies.csv", [_co("acme")])
    rep = _collect(tmp_path, {("greenhouse", "acme"): [_job("greenhouse", "acme", "1", s1_score=0.7)],
                              ("feed", "remotive"): [], ("feed", "jobicy"): []}, use_embeddings=True)
    assert any(n.startswith("S1 skipped: fastembed not installed") for n in rep.stage_notes)
    # Slice 4.4: without the model the pre-rank is the score (the stale 0.7 is replaced), and tiers stay as they were.
    job = runner.load_jobs(tmp_path / "jobs_live.jsonl")[0]
    assert job.s1_score != 0.7 and 0 < job.s1_score <= 1 and rep.prerank == 1 and rep.tier1 is None


def test_collect_workflow_is_a_manual_fallback_and_publishes_only_the_data_branch():
    text = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "collect.yml").read_text(encoding="utf-8")
    # No schedule: the VPS collects daily and sync-oracle.yml starts this one only when data is stale.
    import yaml
    assert set(yaml.safe_load(text)[True]) == {"workflow_dispatch"} and "pull_request" not in text   # `on` reads as True
    assert 'pip install -e ".[enrich,match]"' in text   # langdetect is called for every job
    assert "set -o pipefail" in text                    # a crashed collect must not look green behind tee
    assert ".cache/fastembed" in text and ".cache/esco" in text and ".cache/embeddings.npz" in text
    assert "refs/heads/data" in text and "git push origin main" not in text
    for secret in ("GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY", "CLOUDFLARE_API_TOKEN", "REED_API_KEY",
                   "ADZUNA_APP_KEY", "FRANCE_TRAVAIL_CLIENT_SECRET"):
        assert f"secrets.{secret}" in text
    assert chr(0x2014) not in text


def test_europe_reserve_publishes_a_desired_work_job_the_global_cap_left_out(tmp_path, feeds, monkeypatch):
    from jobcopilot.collect import publish
    monkeypatch.setattr(publish, "max_jobs_from_config", lambda: 1)   # a global list of one
    duties = ("You will run customer discovery with stakeholders, scope AI prototypes and demos, integrate them "
              "with APIs, drive adoption and measure the business value (ROI).")
    write_companies(tmp_path / "companies.csv", [_co("acme")])
    boards = {("greenhouse", "acme"): [
        _job("greenhouse", "acme", "us1", title="Office Coordinator", description="Front desk.", location_raw="Austin, TX", country="US"),
        _job("greenhouse", "acme", "us2", title="Office Manager", description="Front desk.", location_raw="Boston, MA", country="US"),
        _job("greenhouse", "acme", "de", title="Implementation Consultant", description=duties, location_raw="Berlin", country="DE"),
        _job("greenhouse", "acme", "de2", title="Warehouse Clerk", description="Pick and pack.", location_raw="Berlin", country="DE")]}
    rep = _collect(tmp_path, boards)
    site = {j.external_id for j in runner.load_jobs(tmp_path / "site_jobs.jsonl")}
    assert "de" in site and len(site) <= 2    # the global one, plus the Europe job that matches the desired work
    assert any("2 Europe-view jobs seen" in n and "watchlist: 1 employers" in n for n in rep.stage_notes)
    by_ext = {j.external_id: j for j in runner.load_jobs(tmp_path / "jobs_live.jsonl")}
    assert by_ext["de"].fit_score >= 0.35 and by_ext["us1"].fit_score == 0.0     # every market is scored
    import json as _json
    watch = _json.loads((tmp_path / "watchlist.json").read_text(encoding="utf-8"))
    assert watch["greenhouse:acme"]["title"] == "Implementation Consultant" and watch["greenhouse:acme"]["matches"] == 1


def test_self_pruning_keeps_wanted_ranked_and_chosen_jobs_and_shrinks_the_rest(tmp_path, feeds, monkeypatch):
    from jobcopilot.models import Event
    from jobcopilot.site import store
    monkeypatch.setenv("JOBCOPILOT_EVENTS_PATH", str(tmp_path / "events.jsonl"))
    monkeypatch.setenv("JOBCOPILOT_LABELS_PATH", str(tmp_path / "labels.csv"))
    write_companies(tmp_path / "companies.csv", [_co("acme")])
    ranked = _job("greenhouse", "acme", "ranked", title="Depot planner", description="Partner onboarding for customers.")
    wanted = _job("greenhouse", "acme", "wanted", title="Customer Onboarding Manager", description="Hello.")
    saved = _job("greenhouse", "acme", "saved", title="Forklift driver", description="Night shift in a warehouse.")
    noise = _job("greenhouse", "acme", "noise", title="Warehouse operative", description="Night shift in a warehouse.")
    store.append_event(tmp_path / "events.jsonl", Event(ts="2026-10-12T00:00:00Z", type="saved", job_id=saved.id))
    boards = {("greenhouse", "acme"): [ranked, wanted, saved, noise], ("feed", "remotive"): [], ("feed", "jobicy"): []}
    kw = dict(profile="# P\n\n## Proven\n\n- Partner onboarding for customers.\n", keep_ranked=1)
    rep = _collect(tmp_path, boards, **kw)
    by_ext = {j.external_id: j for j in runner.load_jobs(tmp_path / "jobs_live.jsonl")}
    # best pre-rank, desired work in the title, and the owner's own saved job stay in full
    assert all(by_ext[e].s0_pass and by_ext[e].description for e in ("ranked", "wanted", "saved"))
    assert not by_ext["noise"].s0_pass and by_ext["noise"].s0_reason == pipeline.LOW_RANK
    assert by_ext["noise"].description == "" and by_ext["noise"].first_seen   # a minimal record
    assert "low_rank 1" in "\n".join(rep.lines()) and rep.s0_pass == 3
    assert "noise" not in [j.external_id for j in runner.load_jobs(tmp_path / "site_jobs.jsonl")]
    # The next read of the board judges the job afresh; with pruning off it is a full record again.
    _collect(tmp_path, boards, **{**kw, "keep_ranked": 0})
    again = {j.external_id: j for j in runner.load_jobs(tmp_path / "jobs_live.jsonl")}
    assert again["noise"].s0_pass and again["noise"].description and again["noise"].first_seen == by_ext["noise"].first_seen


def test_a_job_with_a_family_is_not_self_pruned(tmp_path, feeds, monkeypatch):
    """Slice F.2: a research or analytics role without AI wording has fit 0 and a low pre-rank, so self-pruning
    dropped it before any family view could see it. A primary family or REVIEW now keeps it in full."""
    monkeypatch.setenv("JOBCOPILOT_EVENTS_PATH", str(tmp_path / "events.jsonl"))
    monkeypatch.setenv("JOBCOPILOT_LABELS_PATH", str(tmp_path / "labels.csv"))
    write_companies(tmp_path / "companies.csv", [_co("acme")])
    ranked = _job("greenhouse", "acme", "ranked", title="Depot planner", description="Partner onboarding for customers.")
    research = _job("greenhouse", "acme", "research", title="Market Research Analyst",
                    description="Market research, competitive analysis and industry research for our clients.")
    noise = _job("greenhouse", "acme", "noise", title="Warehouse operative", description="Night shift in a warehouse.")
    boards = {("greenhouse", "acme"): [ranked, research, noise], ("feed", "remotive"): [], ("feed", "jobicy"): []}
    kw = dict(profile="# P\n\n## Proven\n\n- Partner onboarding for customers.\n", keep_ranked=1)
    rep = _collect(tmp_path, boards, **kw)
    by_ext = {j.external_id: j for j in runner.load_jobs(tmp_path / "jobs_live.jsonl")}
    assert by_ext["research"].s0_pass and by_ext["research"].description and by_ext["research"].fit_score == 0.0
    assert by_ext["noise"].s0_reason == pipeline.LOW_RANK            # no family: pruned as before
    assert rep.family_kept == 1 and rep.families["F8"] == 1
    assert "1 kept from self-pruning by their family" in "\n".join(rep.lines())
    # keep_families: false restores the old behaviour
    monkeypatch.setattr(pipeline, "keep_families_from_config", lambda: False)
    rep = _collect(tmp_path, boards, **kw)
    again = {j.external_id: j for j in runner.load_jobs(tmp_path / "jobs_live.jsonl")}
    assert again["research"].s0_reason == pipeline.LOW_RANK and rep.family_kept == 0
