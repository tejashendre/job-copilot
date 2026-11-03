"""BambooHR, Breezy, Pinpoint and Rippling (slice A.2): field mapping on real saved responses, the refetch of
posting text where the list has none, and Common Crawl tokens. The common checks run in test_ats_adapters."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx

from jobcopilot.collect.ats import bamboohr, breezy, pinpoint, rippling
from jobcopilot.collect.common import BoardError
from jobcopilot.enrich.descriptions import REFETCH_ATS, refetch_description
from jobcopilot.registry import commoncrawl as cc

FIX = Path(__file__).parent / "fixtures" / "ats"


def _mock(url: str, name: str):
    return respx.get(url).mock(return_value=httpx.Response(200, content=(FIX / name).read_bytes()))


def test_pinpoint_has_full_text_and_workplace_type():
    with respx.mock:
        _mock("https://armstrongwatson.pinpointhq.com/postings.json", "pinpoint_armstrongwatson.json")
        jobs = pinpoint.fetch("armstrongwatson")
    j = jobs[0]
    assert j.remote == "hybrid" and j.location_raw == "Newcastle" and j.department == "Financial Planning"
    assert "Key Responsibilities" in j.description and j.employment_type == "Full Time"


def test_breezy_country_code_and_company_name():
    with respx.mock:
        _mock("https://alltrade-industrial-contractors.breezy.hr/json", "breezy_alltrade-industrial-contractors.json")
        jobs = breezy.fetch("alltrade-industrial-contractors")
    assert jobs[0].country == "CA" and jobs[0].company == "Barton Malow Canada" and jobs[0].posted_at == "2026-10-16"


def test_bamboohr_text_comes_from_the_detail_endpoint():
    with respx.mock:
        _mock("https://1010games.bamboohr.com/careers/list", "bamboohr_1010games.json")
        job = bamboohr.fetch("1010games")[0]
        _mock(f"https://1010games.bamboohr.com/careers/{job.external_id}/detail", "bamboohr_1010games_detail.json")
        text = refetch_description(job)
    assert job.location_raw == "Warrington, Cheshire" and job.url == "https://1010games.bamboohr.com/careers/83"
    assert "bamboohr" in REFETCH_ATS and text and "<p>" not in text


def test_bamboohr_missing_board_is_an_error_not_an_empty_board():
    with respx.mock:
        # Live behaviour (3 Nov 2026): an unknown tenant redirects to an HTML page answering 200.
        respx.get("https://gone.bamboohr.com/careers/list").mock(return_value=httpx.Response(302, headers={"location": "/"}))
        respx.get("https://gone.bamboohr.com/").mock(return_value=httpx.Response(200, text="<html>BambooHR</html>"))
        with pytest.raises(BoardError):
            bamboohr.fetch("gone")


def test_rippling_dedupes_rows_per_location_and_refetches_text():
    rows = json.loads((FIX / "rippling_aalo-atomics.json").read_text(encoding="utf-8"))
    extra = dict(rows[0], workLocation={"label": "Remote (United States)", "id": "x"})
    with respx.mock:
        respx.get("https://api.rippling.com/platform/api/ats/v1/board/aalo-atomics/jobs").mock(
            return_value=httpx.Response(200, json=rows + [extra]))
        jobs = rippling.fetch("aalo-atomics")
        assert len(jobs) == 2 and "Remote (United States)" in jobs[0].location_raw
        _mock(f"https://api.rippling.com/platform/api/ats/v1/board/aalo-atomics/jobs/{jobs[0].external_id}",
              "rippling_aalo-atomics_detail.json")
        text = refetch_description(jobs[0])
    assert "rippling" in REFETCH_ATS and len(text) > 100 and "<div>" not in text


@pytest.mark.parametrize("ats,url,token", [
    ("bamboohr", "https://1010games.bamboohr.com/careers/83", "1010games"),
    ("breezy", "https://accredible.breezy.hr/p/abc-engineer", "accredible"),
    ("pinpoint", "https://armstrongwatson.pinpointhq.com/en/postings/x", "armstrongwatson"),
    ("rippling", "https://ats.rippling.com/aalo-atomics/jobs/8d47", "aalo-atomics"),
    ("bamboohr", "https://www.bamboohr.com/pricing", ""),
])
def test_commoncrawl_tokens(ats, url, token):
    p = next(p for p in cc.PATTERNS if p.ats == ats)
    assert cc.extract_token(p, url) == token
