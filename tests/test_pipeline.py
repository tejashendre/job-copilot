"""Pipeline wiring (slice 1.10): feeds as boards, expiry, SmartRecruiters refetch, enrichment, reposts."""

from __future__ import annotations

from datetime import datetime, timezone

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


def _collect(tmp_path, boards, **kw):
    kw.setdefault("rates", RATES)
    kw.setdefault("skills", None)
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
    gone = _job("greenhouse", "acme", "old", title="Data Engineer", location_raw="Berlin, Germany", company="Acme Inc")
    runner.save_jobs(tmp_path / "jobs_live.jsonl", [gone])  # closed in this run: becomes repost history
    a = _job("greenhouse", "acme", "new", title="Senior Data Engineer", location_raw="Berlin, Germany",
             description="Great role in Berlin. 5+ years of experience required. Salary 60000 USD per year.")
    b = _job("greenhouse", "acme", "new2", title="Data Engineer", location_raw="Berlin, Germany")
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
