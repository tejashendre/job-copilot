"""Offline tests for the keyless feeds against saved fixtures, plus manual `live` tests."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import httpx
import pytest
import respx

from jobcopilot.collect.common import BoardError
from jobcopilot.collect.feeds import FEEDS, arbeitnow, expire_feed_jobs, himalayas, jobtech_se
from jobcopilot.models import DESCRIPTION_LIMIT, Ats, Job, Status

FIX = Path(__file__).parent / "fixtures" / "feeds"

CASES = {
    "jobtech_se": ("jobtech_se.json", r"https://jobsearch\.api\.jobtechdev\.se/search.*", {}),
    "himalayas": ("himalayas.json", r"https://himalayas\.app/jobs/api.*", {"max_pages": 1}),
    "remotive": ("remotive.json", r"https://remotive\.com/api/remote-jobs.*", {}),
    "jobicy": ("jobicy.json", r"https://jobicy\.com/api/v2/remote-jobs.*", {}),
    "arbeitnow": ("arbeitnow.json", r"https://www\.arbeitnow\.com/api/job-board-api.*", {"max_pages": 1}),
    "remoteok": ("remoteok.json", r"https://remoteok\.com/api.*", {}),
}


def test_all_six_feeds_registered():
    assert set(FEEDS) == set(CASES)


@pytest.mark.parametrize("name", sorted(CASES))
def test_fetch_fixture(name):
    fixture, pattern, kwargs = CASES[name]
    body = (FIX / fixture).read_bytes()
    with respx.mock:
        respx.get(url__regex=pattern).mock(return_value=httpx.Response(200, content=body))
        jobs = FEEDS[name](**kwargs)
    assert jobs, name
    for j in jobs:
        assert isinstance(j, Job)
        assert j.ats == Ats.FEED.value and j.board == name
        assert j.title and j.company and j.external_id
        assert j.url.startswith("http"), "the source URL is kept for attribution"
        assert j.description and len(j.description) <= DESCRIPTION_LIMIT
        assert "<" not in j.description[:200], "HTML must be stripped"
    assert len({j.id for j in jobs}) == len(jobs)


@pytest.mark.parametrize("name", sorted(CASES))
@pytest.mark.parametrize("status", [429, 500])
def test_http_error_raises_not_empty(name, status):
    _, pattern, kwargs = CASES[name]
    with respx.mock:
        respx.get(url__regex=pattern).mock(return_value=httpx.Response(status))
        with pytest.raises(BoardError):
            FEEDS[name](**kwargs)


@pytest.mark.parametrize("name", sorted(CASES))
def test_timeout_raises_not_empty(name):
    _, pattern, kwargs = CASES[name]
    with respx.mock:
        respx.get(url__regex=pattern).mock(side_effect=httpx.ReadTimeout("slow"))
        with pytest.raises(BoardError):
            FEEDS[name](**kwargs)


@pytest.mark.parametrize("name", sorted(CASES))
def test_wrong_shape_raises(name):
    _, pattern, kwargs = CASES[name]
    with respx.mock:
        respx.get(url__regex=pattern).mock(return_value=httpx.Response(200, json={"unexpected": True}))
        with pytest.raises(BoardError):
            FEEDS[name](**kwargs)


def test_jobtech_fields_and_removed_skipped():
    data = json.loads((FIX / "jobtech_se.json").read_text(encoding="utf-8"))
    data["hits"][1]["removed"] = True
    with respx.mock:
        respx.get(url__regex=CASES["jobtech_se"][1]).mock(return_value=httpx.Response(200, json=data))
        jobs = jobtech_se.fetch()
    assert len(jobs) == 1
    j = jobs[0]
    assert j.country == "SE" and j.location_raw == "Stockholm" and j.posted_at == "2026-10-12"
    assert j.url.startswith("https://arbetsformedlingen.se/")


def test_himalayas_salary_unknown_stays_empty_and_known_kept():
    with respx.mock:
        respx.get(url__regex=CASES["himalayas"][1]).mock(
            return_value=httpx.Response(200, content=(FIX / "himalayas.json").read_bytes()))
        known, unknown = himalayas.fetch(max_pages=1)
    assert (known.salary_min, known.salary_max, known.salary_currency, known.salary_period) == (65400.0, 90000.0, "USD", "year")
    assert unknown.salary_min is None and unknown.salary_currency == "" and unknown.salary_period == ""
    assert known.remote == "remote" and known.location_raw == "United States"
    assert known.posted_at == "2026-10-12"


def test_himalayas_pages_with_cursor_and_stops():
    page = json.loads((FIX / "himalayas.json").read_text(encoding="utf-8"))
    last = dict(page, nextCursor=None, jobs=page["jobs"][:1])
    with respx.mock:
        route = respx.get(url__regex=CASES["himalayas"][1]).mock(
            side_effect=[httpx.Response(200, json=page), httpx.Response(200, json=last)])
        jobs = himalayas.fetch(max_pages=5, pause_s=0)
    assert len(jobs) == 3 and route.call_count == 2
    assert "cursor" in route.calls[1].request.url.params


def test_arbeitnow_unescapes_description_and_empty_salary():
    with respx.mock:
        respx.get(url__regex=CASES["arbeitnow"][1]).mock(
            return_value=httpx.Response(200, content=(FIX / "arbeitnow.json").read_bytes()))
        jobs = arbeitnow.fetch(max_pages=1)
    assert "&lt;" not in jobs[0].description and "&amp;" not in jobs[0].description
    assert jobs[0].salary_min is None


def test_remoteok_skips_legal_notice_and_zero_salary():
    with respx.mock:
        respx.get(url__regex=CASES["remoteok"][1]).mock(
            return_value=httpx.Response(200, content=(FIX / "remoteok.json").read_bytes()))
        jobs = FEEDS["remoteok"]()
    assert len(jobs) == 2
    assert all(j.salary_min is None and j.salary_currency == "" for j in jobs)


def _feed_job(last_seen: str, ats: str = "feed") -> Job:
    return Job(id="x" + last_seen + ats, ats=ats, board="b", external_id="1", company="c", title="t",
               url="https://e.x/1", last_seen=last_seen)


def test_expiry_default_is_seven_days_from_preferences():
    today = date(2026, 10, 12)
    fresh, edge, old, board_job = (_feed_job("2026-10-11"), _feed_job("2026-10-05"),
                                   _feed_job("2026-09-01"), _feed_job("2026-01-01", ats="greenhouse"))
    jobs = [fresh, edge, old, board_job]
    closed = expire_feed_jobs(jobs, today=today)
    assert closed == [edge, old]
    assert fresh.status == Status.LIVE.value and board_job.status == Status.LIVE.value
    assert edge.status == old.status == Status.CLOSED.value


def test_expiry_leaves_unknown_last_seen_and_honours_days():
    unknown = _feed_job("")
    three = _feed_job("2026-10-09")
    assert expire_feed_jobs([unknown, three], today=date(2026, 10, 12), days=3) == [three]
    assert unknown.status == Status.LIVE.value


@pytest.mark.live
@pytest.mark.parametrize("name", sorted(CASES))
def test_live_feed(name):
    kwargs = {k: v for k, v in CASES[name][2].items()}
    jobs = FEEDS[name](**kwargs)
    assert jobs and all(j.url.startswith("http") for j in jobs)
