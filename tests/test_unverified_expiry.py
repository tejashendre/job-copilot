"""A board that fails on every run (Workable from cloud IPs) must not keep its jobs for ever."""

from datetime import datetime, timezone

from jobcopilot.collect import runner
from jobcopilot.collect.common import BoardError
from jobcopilot.models import Company, Job, job_id
from jobcopilot.registry.store import write_companies

NOW = datetime(2026, 10, 20, 6, 0, tzinfo=timezone.utc)


def _job(ext: str, last_seen: str) -> Job:
    return Job(id=job_id("workable", "acme", ext), ats="workable", board="acme", external_id=ext,
               company="Acme", title=f"Role {ext}", url=f"https://apply.workable.com/acme/j/{ext}",
               first_seen="2026-10-01T06:00:00Z", last_seen=last_seen)


def _always_429(ats, board, client):
    raise BoardError("HTTP 429 from apply.workable.com", retryable=True)


def _setup(tmp_path):
    write_companies(tmp_path / "companies.csv",
                    [Company(slug="workable:acme", name="Acme", ats="workable", board="acme", tier=1)])
    runner.save_jobs(tmp_path / "jobs_live.jsonl", [
        _job("old", "2026-10-10T06:00:00Z"),     # last confirmed 10 days ago
        _job("recent", "2026-10-18T06:00:00Z"),  # last confirmed 2 days ago
    ])


def test_failing_board_drops_jobs_unconfirmed_for_more_than_8_days(tmp_path):
    _setup(tmp_path)
    health = runner.run(tmp_path, now=NOW, fetch=_always_429, sleep=lambda s: None,
                        demote_after_days=60, unverified_days=8)
    ids = {j.external_id for j in runner.load_jobs(tmp_path / "jobs_live.jsonl")}
    assert ids == {"recent"}
    assert health.jobs_closed == 1
    assert any("workable:acme" in f for f in health.boards_failed)


def test_feed_jobs_are_not_touched_by_board_expiry():
    feed = Job(id="f1", ats="feed", board="remotive", external_id="1", company="X", title="T",
               url="https://remotive.com/1", last_seen="2026-09-01T00:00:00Z")
    assert runner.unverified_board_jobs([feed], today=NOW.date(), days=8) == []


def test_job_without_last_seen_is_left_alone():
    j = _job("x", "")
    assert runner.unverified_board_jobs([j], today=NOW.date(), days=8) == []
