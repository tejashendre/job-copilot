"""Collector runner: freshness merge, failure handling, rotation, retry, circuit breaker, tiers."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
import respx

from jobcopilot import cli
from jobcopilot.collect import runner
from jobcopilot.collect.common import BoardError
from jobcopilot.models import Company, Job, job_id
from jobcopilot.registry.store import read_companies, write_companies

NOW = datetime(2026, 10, 12, 6, 0, tzinfo=timezone.utc)
FIX = Path(__file__).parent / "fixtures" / "ats"


def _job(ats: str, board: str, ext: str, **kw) -> Job:
    return Job(id=job_id(ats, board, ext), ats=ats, board=board, external_id=ext, company=board,
               title=f"Job {ext}", url=f"https://example.test/{board}/{ext}", **kw)


def _setup(tmp_path: Path, companies: list[Company], previous: list[Job] = ()) -> Path:
    write_companies(tmp_path / "companies.csv", companies)
    runner.save_jobs(tmp_path / "jobs_live.jsonl", list(previous))
    return tmp_path


def _co(board: str, ats: str = "greenhouse", tier: int = 1, **kw) -> Company:
    return Company(slug=f"{ats}:{board}", name=f"{board.title()} Inc", ats=ats, board=board, tier=tier, **kw)


def _fake(boards: dict):
    """boards: board -> list[Job] or an exception to raise. Records calls."""
    calls = []

    def fetch(ats, board, client):
        calls.append(board)
        out = boards[board]
        if isinstance(out, BaseException):
            raise out
        if callable(out):
            return out()
        return [Job.from_dict(j.to_dict()) for j in out]

    fetch.calls = calls
    return fetch


def _run(d: Path, fetch, now=NOW, **kw):
    return runner.run(d, now=now, fetch=fetch, sleep=lambda s: None, demote_after_days=60, **kw)


def _live(d: Path) -> dict[str, Job]:
    return {j.id: j for j in runner.load_jobs(d / "jobs_live.jsonl")}


# ---------------------------------------------------------------- the three "done when" proofs

def test_a_vanished_job_disappears(tmp_path):
    a, b = _job("greenhouse", "acme", "1"), _job("greenhouse", "acme", "2")
    d = _setup(tmp_path, [_co("acme")], [a, b])
    health = _run(d, _fake({"acme": [a]}))
    assert set(_live(d)) == {a.id}
    assert health.jobs_closed == 1 and health.jobs_live == 1


def test_b_failed_board_keeps_its_jobs(tmp_path):
    a = _job("greenhouse", "acme", "1", first_seen="2026-10-01T00:00:00+00:00")
    d = _setup(tmp_path, [_co("acme", consecutive_failures=2)], [a])
    health = _run(d, _fake({"acme": BoardError("HTTP 404 from x")}))
    assert _live(d)[a.id] == a
    assert health.jobs_closed == 0 and health.boards_ok == 0
    assert health.boards_failed == ["greenhouse:acme: HTTP 404 from x"]
    assert read_companies(d / "companies.csv")[0].consecutive_failures == 3


def test_c_timeout_is_never_read_as_empty_board(tmp_path):
    """Real adapter and real HTTP stack: a timeout must keep yesterday's jobs, not close them."""
    a = _job("greenhouse", "acme", "1")
    d = _setup(tmp_path, [_co("acme")], [a])
    with respx.mock:
        route = respx.get(url__regex=r"https://boards-api\.greenhouse\.io/v1/boards/acme/jobs.*")
        route.mock(side_effect=httpx.ReadTimeout("slow"))
        health = runner.run(d, now=NOW, sleep=lambda s: None, demote_after_days=60)
    assert route.call_count == runner.RETRIES + 1
    assert set(_live(d)) == {a.id}
    assert health.jobs_closed == 0 and len(health.boards_failed) == 1
    assert "ReadTimeout" in health.boards_failed[0]


def test_successful_empty_board_closes_its_jobs(tmp_path):
    a = _job("greenhouse", "acme", "1")
    d = _setup(tmp_path, [_co("acme")], [a])
    health = _run(d, _fake({"acme": []}))
    assert _live(d) == {} and health.jobs_closed == 1


# ---------------------------------------------------------------- merge details

def test_first_seen_kept_last_seen_updated_company_from_registry(tmp_path):
    old = _job("lever", "acme", "1", first_seen="2026-10-01T00:00:00+00:00", last_seen="2026-10-11T00:00:00+00:00")
    d = _setup(tmp_path, [_co("acme", ats="lever")], [old])
    _run(d, _fake({"acme": [_job("lever", "acme", "1"), _job("lever", "acme", "2")]}))
    live = _live(d)
    assert live[old.id].first_seen == "2026-10-01T00:00:00+00:00"
    assert live[old.id].last_seen == "2026-10-12T06:00:00+00:00"
    new = live[job_id("lever", "acme", "2")]
    assert new.first_seen == new.last_seen == "2026-10-12T06:00:00+00:00"
    assert {j.company for j in live.values()} == {"Acme Inc"}


def test_jobs_file_sorted_by_id_and_health_written(tmp_path):
    jobs = [_job("greenhouse", "acme", str(n)) for n in range(20)]
    d = _setup(tmp_path, [_co("acme")])
    _run(d, _fake({"acme": jobs}))
    ids = [json.loads(line)["id"] for line in (d / "jobs_live.jsonl").read_text().splitlines()]
    assert ids == sorted(ids) and len(ids) == 20
    h = json.loads((d / "run_health.json").read_text())
    assert h["boards_ok"] == 1 and h["jobs_seen"] == 20 and h["per_ats"] == {"greenhouse": {"ok": 1, "failed": 0, "jobs": 20}}


def test_jobs_of_boards_not_in_rotation_or_unsupported_are_kept(tmp_path):
    keep = _job("feed", "jobtech", "9")
    resting = next(_co(f"b{n}", tier=2) for n in range(50) if not runner.in_rotation(_co(f"b{n}", tier=2), NOW))
    other = _job("greenhouse", resting.board, "1")
    d = _setup(tmp_path, [resting], [keep, other])
    fetch = _fake({})
    _run(d, fetch)
    assert fetch.calls == [] and set(_live(d)) == {keep.id, other.id}


# ---------------------------------------------------------------- rotation

def test_tier1_every_run_tier2_once_per_rotation():
    week = [NOW + timedelta(days=n) for n in range(runner.ROTATION_DAYS)]
    t1 = _co("alpha", tier=1)
    assert all(runner.in_rotation(t1, day) for day in week)
    for n in range(30):
        c = _co(f"board{n}", tier=2)
        assert sum(runner.in_rotation(c, day) for day in week) == 1
    seen = {next(i for i, day in enumerate(week) if runner.in_rotation(_co(f"board{n}", tier=2), day)) for n in range(200)}
    assert len(seen) == runner.ROTATION_DAYS  # spread over the whole week


# ---------------------------------------------------------------- retry and circuit breaker

def test_transient_error_retried_then_succeeds(tmp_path):
    attempts = iter([BoardError("HTTP 503", retryable=True), [_job("greenhouse", "acme", "1")]])

    def flaky():
        x = next(attempts)
        if isinstance(x, BaseException):
            raise x
        return x

    d = _setup(tmp_path, [_co("acme")])
    sleeps = []
    health = runner.run(d, now=NOW, fetch=_fake({"acme": flaky}), sleep=sleeps.append, demote_after_days=60)
    assert health.boards_ok == 1 and len(_live(d)) == 1
    assert sleeps == [runner.BACKOFF_SECONDS]


def test_permanent_error_not_retried(tmp_path):
    d = _setup(tmp_path, [_co("acme")])
    fetch = _fake({"acme": BoardError("HTTP 404")})
    _run(d, fetch)
    assert fetch.calls == ["acme"]


def test_error_already_retried_by_the_adapter_is_not_read_again_but_counts_for_the_breaker(tmp_path):
    d = _setup(tmp_path, [_co("acme")])
    fetch = _fake({"acme": BoardError("HTTP 429", retryable=True, retry_board=False)})
    health = _run(d, fetch)
    assert fetch.calls == ["acme"] and len(health.boards_failed) == 1


def test_breaker_opens_per_host_and_failed_boards_keep_jobs(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "MAX_WORKERS", 1)  # deterministic order
    down = [_co(f"g{n}") for n in range(8)]
    up = _co("fine", ats="lever")
    prev = [_job("greenhouse", c.board, "1") for c in down]
    d = _setup(tmp_path, down + [up], prev)
    boards = {c.board: BoardError("HTTP 503", retryable=True) for c in down} | {"fine": [_job("lever", "fine", "1")]}
    fetch = _fake(boards)
    health = _run(d, fetch)
    gh_calls = [b for b in fetch.calls if b.startswith("g")]
    assert len(gh_calls) == runner.BREAKER_THRESHOLD  # then the host is skipped
    # g0 fails 3 attempts, g1 fails 2 more (5 = threshold) and is cut off mid-retry with g2..g7.
    assert sum("circuit open" in f for f in health.boards_failed) == 7
    assert health.breakers == {"greenhouse": "5 transient failures in a row; last g1: HTTP 503"}
    assert "breakers" in json.loads((d / "run_health.json").read_text(encoding="utf-8"))
    assert health.per_ats["greenhouse"]["failed"] == 8 and health.per_ats["lever"]["ok"] == 1
    assert {j.id for j in prev} <= set(_live(d))


def test_workday_budget_keeps_prior_jobs_and_reports_deferral(tmp_path):
    from jobcopilot.collect.ats.workday import CollectionDeferred

    company = _co("example.wd1/Careers", ats="workday")
    previous = _job("workday", company.board, "1")
    folder = _setup(tmp_path, [company], [previous])
    health = _run(folder, _fake({company.board: CollectionDeferred("time limit")}))
    assert health.skipped == [f"{company.slug}: time limit"]
    assert health.boards_failed == [] and health.jobs_closed == 0
    assert previous.id in _live(folder)
    assert read_companies(folder / "companies.csv")[0].consecutive_failures == 0


def test_workday_breaker_is_per_tenant(tmp_path, monkeypatch):
    """18 Nov 2026: a few 429s from wd1 tenants opened one shared `workday` breaker and 471 boards were
    skipped. Two throttled tenants (5 failed attempts together) must not stop the other tenants."""
    monkeypatch.setattr(runner, "MAX_WORKERS", 1)  # deterministic order
    throttled = [_co("3m.wd1/Search", ats="workday"), _co("aampower.wd1/aam-career-site", ats="workday")]
    fine = [_co(f"t{n}.wd{n}/Careers", ats="workday") for n in range(1, 6)]
    prev = [_job("workday", c.board, "1") for c in throttled]
    d = _setup(tmp_path, throttled + fine, prev)
    boards = {c.board: BoardError("HTTP 429", retryable=True) for c in throttled}
    boards |= {c.board: [_job("workday", c.board, "1")] for c in fine}
    health = _run(d, _fake(boards))
    assert health.per_ats["workday"]["ok"] == 5 and health.per_ats["workday"]["failed"] == 2
    assert not any("circuit open" in f for f in health.boards_failed)
    assert {j.id for j in prev} <= set(_live(d))  # throttled boards keep their jobs


def test_workday_tenant_breaker_opens_for_that_tenant_only(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "MAX_WORKERS", 1)
    same = [_co(f"big.wd1/Site{n}", ats="workday") for n in range(3)]  # one tenant, three career sites
    other = _co("other.wd1/Careers", ats="workday")
    d = _setup(tmp_path, same + [other])
    boards = {c.board: BoardError("HTTP 429", retryable=True) for c in same} | {other.board: [_job("workday", other.board, "1")]}
    health = _run(d, _fake(boards))
    assert health.breakers == {"workday:big.wd1": "5 transient failures in a row; last big.wd1/Site1: HTTP 429"}
    assert sum("circuit open for workday:big.wd1" in f for f in health.boards_failed) == 2
    assert health.per_ats["workday"]["ok"] == 1


def test_adapter_bug_fails_one_board_not_the_run(tmp_path):
    d = _setup(tmp_path, [_co("bad"), _co("good")])
    health = _run(d, _fake({"bad": KeyError("oops"), "good": [_job("greenhouse", "good", "1")]}))
    assert health.boards_ok == 1 and health.boards_failed == ["greenhouse:bad: unexpected KeyError: 'oops'"]


# ---------------------------------------------------------------- company stats and tiers

def test_company_stats_and_demotion(tmp_path):
    c = _co("acme", tier=1, last_ok="2026-10-11T18:00:00+00:00", days_without_pass=59)
    d = _setup(tmp_path, [c])
    _run(d, _fake({"acme": [_job("greenhouse", "acme", "1")]}))
    saved = read_companies(d / "companies.csv")[0]
    assert saved.last_ok == "2026-10-12T06:00:00+00:00" and saved.last_job_count == 1
    assert saved.days_without_pass == 60 and saved.tier == 2  # one calendar day later
    assert saved.consecutive_failures == 0


def test_two_runs_same_day_do_not_add_days(tmp_path):
    c = _co("acme", last_ok="2026-10-12T01:00:00+00:00", days_without_pass=5)
    d = _setup(tmp_path, [c])
    _run(d, _fake({"acme": []}))
    assert read_companies(d / "companies.csv")[0].days_without_pass == 5


def test_s0_pass_resets_days_but_does_not_promote(tmp_path):
    # Promotion needs S1 (assign_tiers); any S0 pass promoting made almost every board tier 1.
    c = _co("acme", tier=2, last_ok="2026-10-01T00:00:00+00:00", days_without_pass=30)
    d = _setup(tmp_path, [c])
    passing = _job("greenhouse", "acme", "1", s0_pass=True)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(runner, "in_rotation", lambda c, now: True)
        _run(d, _fake({"acme": [passing]}))
    saved = read_companies(d / "companies.csv")[0]
    assert (saved.tier, saved.days_without_pass, saved.last_pass_count) == (2, 0, 1)


def test_assign_tiers_top_quarter_by_best_s1_and_capped():
    cos = [_co(f"b{n}", tier=1 if n % 2 else 2) for n in range(10)] + [_co("nopass", tier=1)]
    jobs = [_job("greenhouse", f"b{n}", "x", s0_pass=True, s1_score=n / 10) for n in range(10)]
    jobs += [_job("greenhouse", "b0", "best", s0_pass=True, s1_score=0.95),          # best job counts, not the mean
             _job("greenhouse", "b1", "dropped", s0_pass=False, s1_score=0.99),     # S0 drop: not scored
             _job("greenhouse", "b2", "closed", s0_pass=True, s1_score=0.99, status="closed"),
             _job("feed", "remotive", "f", s0_pass=True, s1_score=1.0)]
    assert runner.assign_tiers(cos, jobs, max_tier1=1500) == 3   # ceil(10 boards / 4)
    assert {c.board for c in cos if c.tier == 1} == {"b0", "b9", "b8"}
    assert runner.assign_tiers(cos, jobs, max_tier1=2) == 2
    assert {c.board for c in cos if c.tier == 1} == {"b0", "b9"}
    assert runner.assign_tiers(cos, [], max_tier1=1500) == 0     # no scores: nothing is tier 1


def test_due_boards_are_interleaved_across_hosts():
    boards = [_co(f"a{n}", ats="ashby") for n in range(3)] + [_co("g0"), _co("r0", ats="recruitee")]
    assert [c.board for c in runner.interleave_by_host(boards)] == ["a0", "g0", "r0", "a1", "a2"]


def test_recruitee_requests_are_paced_per_host(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "MAX_WORKERS", 1)
    cos = [_co(f"r{n}", ats="recruitee") for n in range(4)] + [_co(f"g{n}") for n in range(4)]
    d = _setup(tmp_path, cos)
    sleeps = []
    runner.run(d, now=NOW, fetch=_fake({c.board: [] for c in cos}), sleep=sleeps.append, demote_after_days=60)
    gap = runner.HOST_PACE_SECONDS["recruitee"]
    # The fake sleep returns at once, so each later Recruitee request waits one more gap; Greenhouse never waits.
    assert len(sleeps) == 3 and [round(s / gap) for s in sleeps] == [1, 2, 3]


def test_companies_csv_round_trip(tmp_path):
    c = _co("acme", tier=2, sponsor_uk=True, domain="acme.test", country_hq="NL")
    write_companies(tmp_path / "c.csv", [c])
    assert read_companies(tmp_path / "c.csv") == [c]


# ---------------------------------------------------------------- CLI

def test_cli_collect_against_fixture(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("jobcopilot.collect.feeds.FEEDS", {})  # feeds are covered in test_pipeline.py
    monkeypatch.setattr("jobcopilot.collect.feeds.KEYED_FEEDS", {})
    monkeypatch.setattr("jobcopilot.pipeline.load_embedder", lambda: None)  # S1 is covered in test_match.py
    _setup(tmp_path, [_co("stripe")])
    with respx.mock:
        respx.get(url__regex=r"https://boards-api\.greenhouse\.io/v1/boards/stripe/jobs.*").mock(
            return_value=httpx.Response(200, content=(FIX / "greenhouse_stripe.json").read_bytes()))
        assert cli.main(["collect", "--data-dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "boards:   1 ok, 0 failed" in out
    assert "merge:    2 seen, 2 live, 0 closed" in out
    assert len(_live(tmp_path)) == 2


def test_cli_collect_without_registry(tmp_path, capsys):
    assert cli.main(["collect", "--data-dir", str(tmp_path)]) == 1
    assert "companies.csv is missing" in capsys.readouterr().out


def test_hand_picked_boards_stay_tier_1_whatever_their_score():
    from jobcopilot.models import Company, Job
    picked = Company(slug="ashby:qonto", name="Qonto", ats="ashby", board="qonto", found_via="manual", tier=1)
    found = [Company(slug=f"greenhouse:c{i}", name=f"C{i}", ats="greenhouse", board=f"c{i}", found_via="commoncrawl")
             for i in range(8)]
    jobs = [Job(id=f"j{i}", ats="greenhouse", board=f"c{i}", external_id=str(i), company="C", title="T",
                url="u", s0_pass=True, s1_score=0.9 - i * 0.1) for i in range(8)]
    jobs.append(Job(id="q", ats="ashby", board="qonto", external_id="q", company="Qonto", title="T",
                    url="u", s0_pass=True, s1_score=0.01))   # lowest score of all
    runner.assign_tiers([picked, *found], jobs, max_tier1=1500)
    assert picked.tier == 1
    assert sum(c.tier == 1 for c in found) == 3   # top quarter of 9 scored boards, rounded up; the pin is extra
