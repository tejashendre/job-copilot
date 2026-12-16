"""Workday adapter against real responses (tests/fixtures/ats/workday_*), refetch of its descriptions,
and Common Crawl token extraction for myworkdayjobs.com."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import httpx
import pytest
import respx

from jobcopilot.collect.ats import ADAPTERS, workday
from jobcopilot.collect.common import BoardError
from jobcopilot.enrich.descriptions import REFETCH_ATS, refetch_description
from jobcopilot.registry import commoncrawl as cc

FIX = Path(__file__).parent / "fixtures" / "ats"
BOARD = "nvidia.wd5/NVIDIAExternalCareerSite"
API = "https://nvidia.wd5.myworkdayjobs.com/wday/cxs/nvidia/NVIDIAExternalCareerSite"
TODAY = date(2026, 11, 3)


def test_cooldown_over_budget_defers_without_reading_a_partial_board():
    pace = workday.RequestPacer(clock=lambda: 0, budget_seconds=10)
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(429, headers={"Retry-After": "20"})),
                      event_hooks=pace.hooks()) as client:
        client.post(API + "/jobs")
        with pytest.raises(workday.CollectionDeferred):
            workday.fetch(BOARD, client)
        assert client.get("https://example.org/jobs").status_code == 429


def test_collection_spaces_pages_across_tenants_and_shares_cooldown():
    now = [0.0]
    starts = []

    def advance(seconds):
        now[0] += seconds

    def respond(request):
        starts.append(now[0])
        if len(starts) == 2:
            return httpx.Response(429, headers={"Retry-After": "12"})
        return httpx.Response(200)

    pace = workday.RequestPacer(clock=lambda: now[0], sleep=advance)
    with httpx.Client(transport=httpx.MockTransport(respond), event_hooks=pace.hooks()) as client:
        client.post(API + "/jobs")
        client.post(API + "/jobs")
        client.get("https://example.org/jobs")
        client.get("https://other.wd1.myworkdayjobs.com/wday/cxs/other/Careers/job/1")
        client.post(API + "/jobs")
    assert starts[:4] == [0, 1, 1, 13]
    assert starts[4] >= 14


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(workday, "PAUSE", 0)


def _pages(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    assert body["limit"] == workday.PAGE and body["appliedFacets"] == {} and body["searchText"] == ""
    name = "workday_nvidia_list_p1.json" if body["offset"] == 0 else "workday_nvidia_list_p2.json"
    return httpx.Response(200, content=(FIX / name).read_bytes())


def test_fetch_reads_every_page_and_skips_stubs():
    with respx.mock:
        route = respx.post(f"{API}/jobs").mock(side_effect=_pages)
        jobs = workday.fetch(BOARD, today=TODAY)
    assert route.call_count == 2                      # total 5 at PAGE 4 (fixture _small_pages): two pages
    assert len(jobs) == 4                             # 3 + 1 real postings, the title-less stub dropped
    assert "workday" in ADAPTERS
    nl = next(j for j in jobs if j.location_raw == "Netherlands, Remote")
    assert nl.country == "NL" and nl.remote == "remote" and nl.posted_at == "2026-11-03"
    assert nl.url.startswith("https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite/job/Netherlands-Remote/")
    assert nl.external_id.startswith("/job/") and nl.description == "" and nl.ats == "workday"
    two = next(j for j in jobs if j.external_id.startswith("/job/US-CA-Santa-Clara/"))
    assert two.location_raw == "2 Locations" and two.country == "US"   # from the posting path
    assert len({j.id for j in jobs}) == 4


@pytest.fixture(autouse=True)
def _small_pages(monkeypatch):
    # The fixture's page 1 holds 4 entries and says total 5, so a page size of 4 reads exactly 2 pages.
    monkeypatch.setattr(workday, "PAGE", 4)


def test_failed_page_is_a_board_error_never_an_empty_board():
    with respx.mock:
        respx.post(f"{API}/jobs").mock(side_effect=[
            httpx.Response(200, content=(FIX / "workday_nvidia_list_p1.json").read_bytes()),
            httpx.Response(503)])
        with pytest.raises(BoardError) as exc:
            workday.fetch(BOARD, today=TODAY)
    assert exc.value.retryable and exc.value.retry_board   # a 5xx is not retried in place: the runner reads it again
    with respx.mock:
        respx.post(f"{API}/jobs").mock(return_value=httpx.Response(200, json={"unexpected": True}))
        with pytest.raises(BoardError):
            workday.fetch(BOARD, today=TODAY)


def test_bad_board_token_is_refused():
    with pytest.raises(BoardError):
        workday.fetch("nvidia")


@pytest.mark.parametrize("text,expected", [
    ("Posted Today", "2026-11-03"), ("Posted Yesterday", "2026-11-02"), ("Posted 3 Days Ago", "2026-10-31"),
    ("Posted 30+ Days Ago", "2026-10-04"), ("", ""), ("Posted recently", ""),
])
def test_posted_date(text, expected):
    assert workday.posted_date(text, TODAY) == expected


@pytest.mark.parametrize("loc,path,expected", [
    ("Netherlands, Remote", "", "NL"), ("Germany, Munich", "", "DE"), ("US, CA, Santa Clara", "", "US"),
    ("2 Locations", "/job/Germany-Munich/X_JR1", "DE"), ("2 Locations", "/job/United-Kingdom-London/X", "GB"),
    ("2 Locations", "/job/Somewhere/X", ""),
    # US state and Canadian province codes after a city are not countries (18 Nov 2026 data: 22 of 243
    # published Workday jobs, e.g. "Lafayette, IN" shown as India, "Montgomery, AL" as Albania).
    ("Lafayette, IN", "", "US"), ("Montgomery, AL", "", "US"), ("Baltimore, MD", "", "US"),
    ("Portland, ME", "", "US"), ("Wilmington, DE", "", "US"), ("Toronto, ON", "", "CA"),
    ("Pune, IN", "", "IN"), ("Berlin, DE", "", "DE"), ("Amsterdam, NL", "", "NL"),
])
def test_location_country(loc, path, expected):
    assert workday.location_country(loc, path) == expected


def test_refetch_fills_workday_description_from_the_detail_endpoint():
    with respx.mock:
        respx.post(f"{API}/jobs").mock(side_effect=_pages)
        job = workday.fetch(BOARD, today=TODAY)[0]
        detail = respx.get(f"{API}{job.external_id}").mock(
            return_value=httpx.Response(200, content=(FIX / "workday_nvidia_detail.json").read_bytes()))
        text = refetch_description(job)
    assert "workday" in REFETCH_ATS and detail.called
    assert text.startswith("NVIDIA") and "<p>" not in text


@pytest.mark.parametrize("url,token", [
    ("https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite/job/X", "nvidia.wd5/NVIDIAExternalCareerSite"),
    ("https://siemens.wd3.myworkdayjobs.com/en-US/Careers", "siemens.wd3/Careers"),
    ("https://nvidia.wd5.myworkdayjobs.com/wday/cxs/nvidia/Site/jobs", ""),
    ("https://www.myworkdayjobs.com/Site", ""),
    ("https://nvidia.wd5.myworkdayjobs.com/", ""),
])
def test_commoncrawl_workday_token(url, token):
    p = next(p for p in cc.PATTERNS if p.ats == "workday")
    assert p.surt == "com,myworkdayjobs,"
    assert cc.extract_token(p, url) == token


def test_discovery_probe_reads_one_page_only():
    from jobcopilot.registry.verify import board_jobs
    with httpx.Client() as client, respx.mock:
        route = respx.post(f"{API}/jobs").mock(side_effect=_pages)
        jobs = board_jobs("workday", BOARD, client)
    assert route.call_count == 1 and len(jobs) == 3


def test_a_429_page_is_asked_again_in_place_and_earlier_pages_are_kept(monkeypatch):
    waits = []
    monkeypatch.setattr(workday, "SLEEP", waits.append)
    p1 = (FIX / "workday_nvidia_list_p1.json").read_bytes()
    p2 = (FIX / "workday_nvidia_list_p2.json").read_bytes()
    with respx.mock:
        route = respx.post(f"{API}/jobs").mock(side_effect=[
            httpx.Response(200, content=p1), httpx.Response(429, headers={"Retry-After": "7"}),
            httpx.Response(429, headers={"Retry-After": "3600"}), httpx.Response(200, content=p2)])
        jobs = workday.fetch(BOARD, today=TODAY)
    assert route.call_count == 4 and len(jobs) == 4      # page 1 read once, page 2 asked three times
    assert waits == [0, 7.0, workday.RETRY_AFTER_CAP]  # PAUSE, then Retry-After, then the cap


def test_429_that_never_clears_is_still_a_retryable_board_error(monkeypatch):
    waits = []
    monkeypatch.setattr(workday, "SLEEP", waits.append)
    with respx.mock:
        route = respx.post(f"{API}/jobs").mock(return_value=httpx.Response(429))
        with pytest.raises(BoardError) as exc:
            workday.fetch(BOARD, today=TODAY)
    assert exc.value.retryable and not exc.value.retry_board and route.call_count == len(workday.PAGE_RETRY_WAITS) + 1
    assert waits == list(workday.PAGE_RETRY_WAITS)     # no Retry-After header: the starting values
