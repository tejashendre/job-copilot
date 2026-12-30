"""Offline tests for the 8 ATS adapters against saved fixtures, plus manual `live` tests."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx

from jobcopilot.collect.ats import ADAPTERS, fetch
from jobcopilot.collect.common import BoardError, country_from_location, country_iso, html_to_text, iso_date
from jobcopilot.models import DESCRIPTION_LIMIT, Job, job_id

FIX = Path(__file__).parent / "fixtures" / "ats"

# ats -> (board, fixture file, url regex, expected job count, expected country of job 0)
CASES = {
    "greenhouse": ("stripe", "greenhouse_stripe.json", r"https://boards-api\.greenhouse\.io/v1/boards/stripe/jobs.*"),
    "lever": ("spotify", "lever_spotify.json", r"https://api\.lever\.co/v0/postings/spotify.*"),
    "ashby": ("ramp", "ashby_ramp.json", r"https://api\.ashbyhq\.com/posting-api/job-board/ramp.*"),
    "workable": ("blueground", "workable_blueground.json", r"https://apply\.workable\.com/api/v1/widget/accounts/blueground.*"),
    "smartrecruiters": ("ubisoft2", "smartrecruiters_ubisoft2.json", r"https://api\.smartrecruiters\.com/v1/companies/ubisoft2/postings.*"),
    "recruitee": ("bunq", "recruitee_bunq.json", r"https://bunq\.recruitee\.com/api/offers/.*"),
    "personio": ("personio-gmbh", "personio_personio-gmbh.xml", r"https://personio-gmbh\.jobs\.personio\.de/xml.*"),
    "teamtailor": ("tibber", "teamtailor_tibber.rss", r"https://tibber\.teamtailor\.com/jobs\.rss.*"),
    "bamboohr": ("1010games", "bamboohr_1010games.json", r"https://1010games\.bamboohr\.com/careers/list"),
    "breezy": ("alltrade-industrial-contractors", "breezy_alltrade-industrial-contractors.json",
               r"https://alltrade-industrial-contractors\.breezy\.hr/json"),
    "pinpoint": ("armstrongwatson", "pinpoint_armstrongwatson.json", r"https://armstrongwatson\.pinpointhq\.com/postings\.json"),
    "rippling": ("aalo-atomics", "rippling_aalo-atomics.json",
                 r"https://api\.rippling\.com/platform/api/ats/v1/board/aalo-atomics/jobs"),
}
NO_TEXT_IN_LIST = {"smartrecruiters", "bamboohr", "breezy", "rippling"}   # text comes later (refetch) or never


def test_all_eight_adapters_registered():
    # Workday (POST with paging, no description in the list) has its own file: tests/test_workday.py.
    assert set(ADAPTERS) == set(CASES) | {"workday"}


@pytest.mark.parametrize("ats", sorted(CASES))
def test_fetch_fixture(ats):
    board, fixture, pattern = CASES[ats]
    body = (FIX / fixture).read_bytes()
    with respx.mock:
        respx.get(url__regex=pattern).mock(return_value=httpx.Response(200, content=body))
        jobs = fetch(ats, board)
    assert len(jobs) == 2
    for j in jobs:
        assert isinstance(j, Job)
        assert j.ats == ats and j.board == board
        assert j.title and j.title == j.title.strip()
        assert j.url.startswith("https://")
        assert j.external_id
        assert j.id == job_id(ats, board, j.external_id)
        assert len(j.description) <= DESCRIPTION_LIMIT
        assert "<" not in j.description and "&nbsp;" not in j.description
        assert len(j.country) in (0, 2)
        assert j.remote in ("", "remote", "hybrid", "onsite")
    assert len({j.id for j in jobs}) == 2
    if ats not in NO_TEXT_IN_LIST:
        assert all(j.description for j in jobs)


def test_country_and_remote_mapping():
    gh = {j.external_id: j for j in _load("greenhouse")}
    assert all(len(j.country) in (0, 2) for j in gh.values())
    sr = _load("smartrecruiters")[0]
    assert (sr.country, sr.location_raw) == ("ES", "Barcelona, CT, Spain")
    lv = _load("lever")[0]
    assert lv.country == "GB" and lv.remote == "hybrid"
    rc = _load("recruitee")[0]
    assert rc.country == "NL" and rc.remote == "hybrid"
    tt = _load("teamtailor")[0]
    assert tt.remote == "hybrid" and tt.country == ""  # two countries: not clear
    wk = _load("workable")
    assert wk[0].country == "GR" and wk[1].country == "AT" and wk[0].company == "Blueground"


def _load(ats):
    board, fixture, pattern = CASES[ats]
    with respx.mock:
        respx.get(url__regex=pattern).mock(return_value=httpx.Response(200, content=(FIX / fixture).read_bytes()))
        return fetch(ats, board)


@pytest.mark.parametrize("ats", sorted(CASES))
@pytest.mark.parametrize("status", [404, 429, 500])
def test_http_error_raises(ats, status):
    board, _, pattern = CASES[ats]
    with respx.mock:
        respx.get(url__regex=pattern).mock(return_value=httpx.Response(status, text="nope"))
        with pytest.raises(BoardError):
            fetch(ats, board)


@pytest.mark.parametrize("ats", sorted(CASES))
def test_network_error_raises(ats):
    board, _, pattern = CASES[ats]
    with respx.mock:
        respx.get(url__regex=pattern).mock(side_effect=httpx.ConnectTimeout("slow"))
        with pytest.raises(BoardError):
            fetch(ats, board)


@pytest.mark.parametrize("ats", sorted(CASES))
def test_garbage_body_raises(ats):
    board, _, pattern = CASES[ats]
    with respx.mock:
        respx.get(url__regex=pattern).mock(return_value=httpx.Response(200, content=b"<html>not a feed</html>"))
        with pytest.raises(BoardError):
            fetch(ats, board)


@pytest.mark.parametrize("ats,body", [
    ("greenhouse", b'{"jobs": [], "meta": {"total": 0}}'),
    ("lever", b"[]"),
    ("ashby", b'{"jobs": []}'),
    ("workable", b'{"name": "x", "jobs": []}'),
    ("smartrecruiters", b'{"offset":0,"limit":100,"totalFound":0,"content":[]}'),
    ("recruitee", b'{"offers": []}'),
    ("personio", b"<workzag-jobs></workzag-jobs>"),
    ("teamtailor", b'<rss version="2.0"><channel><title>X</title></channel></rss>'),
])
def test_valid_empty_board_is_empty_list(ats, body):
    board, _, pattern = CASES[ats]
    with respx.mock:
        respx.get(url__regex=pattern).mock(return_value=httpx.Response(200, content=body))
        assert fetch(ats, board) == []


def test_unknown_ats_raises():
    with pytest.raises(BoardError):
        fetch("nope", "x")


def test_smartrecruiters_paginates():
    page1 = {"totalFound": 2, "content": [_sr(1)]}
    page2 = {"totalFound": 2, "content": [_sr(2)]}
    with respx.mock:
        route = respx.get(url__regex=r"https://api\.smartrecruiters\.com/v1/companies/c/postings.*")
        route.side_effect = [httpx.Response(200, json=page1), httpx.Response(200, json=page2)]
        jobs = fetch("smartrecruiters", "c")
    assert [j.external_id for j in jobs] == ["1", "2"]


def _sr(n):
    return {"id": str(n), "name": f"Job {n}", "company": {"identifier": "c", "name": "C"}, "location": {"country": "de"}}


def test_description_trimmed():
    assert len(html_to_text("<p>" + "a" * 10000 + "</p>")) == DESCRIPTION_LIMIT


def test_html_to_text_plain_output():
    out = html_to_text("<p>One&nbsp;two</p><ul><li>A</li><li>B</li></ul><script>x()</script>")
    assert out == "One two\n\n- A\n- B"
    assert html_to_text("&lt;p&gt;Hi &amp;amp; bye&lt;/p&gt;", unescape_first=True) == "Hi & bye"


def test_helpers():
    assert country_iso("Germany") == "DE" and country_iso("gb") == "GB" and country_iso("Atlantis") == ""
    assert country_from_location("Berlin, Germany") == "DE" and country_from_location("Dublin") == ""
    assert iso_date(1782214185805) == "2026-06-23" and iso_date("Tue, 06 Oct 2026 15:26:08 +0200") == "2026-10-06"
    assert iso_date("garbage") == ""


# Live tests: run by hand with `pytest -m live`. Never in CI.
LIVE = {"greenhouse": "stripe", "lever": "spotify", "ashby": "ramp", "workable": "blueground",
        "smartrecruiters": "ubisoft2", "recruitee": "bunq", "personio": "personio-gmbh", "teamtailor": "tibber"}


@pytest.mark.live
@pytest.mark.parametrize("ats", sorted(LIVE))
def test_live_fetch(ats):
    jobs = fetch(ats, LIVE[ats])
    assert jobs and all(j.title and j.url for j in jobs)
