"""Offline tests for the registry seed: seed file, yc-oss resolution, merge, CSV round trip, counts, CLI."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx

from jobcopilot.collect.ats import ADAPTERS
from jobcopilot.models import Company
from jobcopilot.registry import build as build_mod
from jobcopilot.registry import seed as seed_mod
from jobcopilot.registry import yc as yc_mod
from jobcopilot.registry.store import read_companies, write_companies
from jobcopilot.registry.verify import board_job_count

FIX = Path(__file__).parent / "fixtures"
ATS_FIX = FIX / "ats"
YC = json.loads((FIX / "registry" / "yc_sample.json").read_text(encoding="utf-8"))


def test_seed_file_lists_the_v3_france_boards_and_the_ai_deployment_employers():
    seed = seed_mod.load_seed()
    slugs = {c.slug for c in seed}
    assert len(seed) == 38 and len(slugs) == 38
    assert {"ashby:mistral.ai", "greenhouse:datadog", "lever:malt", "smartrecruiters:lesaffre"} <= slugs
    assert {"ashby:openai", "greenhouse:anthropic", "greenhouse:celonis", "lever:palantir"} <= slugs
    assert all(c.ats in ADAPTERS and c.tier == 1 and c.found_via == "manual" for c in seed)


def test_seed_with_unknown_ats_is_rejected(tmp_path):
    p = tmp_path / "s.csv"
    p.write_text("ats,board,name,country_hq\nnotanats,x,X,FR\n", encoding="utf-8")
    with pytest.raises(ValueError):
        seed_mod.load_seed(p)


def test_candidate_tokens_prefer_domain_label_and_skip_short_or_duplicate():
    toks = yc_mod.candidate_tokens(YC[1])
    assert toks[0] == "acme-robotics"
    assert "acmerobotics" in toks and len(toks) == len(set(toks))
    assert yc_mod.candidate_tokens({"name": "AI", "slug": "ai", "website": "https://ai.io"}) == []
    assert yc_mod.domain_of("https://www.acme-robotics.io/about") == "acme-robotics.io"


def test_verify_never_reads_a_failure_as_an_empty_board():
    with httpx.Client() as client, respx.mock:
        respx.get(url__regex=r"https://api\.lever\.co/.*").mock(return_value=httpx.Response(404))
        assert board_job_count("lever", "nope", client) is None
        respx.get(url__regex=r"https://api\.lever\.co/.*").mock(return_value=httpx.Response(200, json=[]))
        assert board_job_count("lever", "empty", client) == 0
        respx.get(url__regex=r"https://api\.lever\.co/.*").mock(side_effect=httpx.ReadTimeout("slow"))
        assert board_job_count("lever", "slow", client) is None


def test_resolve_probes_apis_and_writes_only_verified_boards():
    lever = (ATS_FIX / "lever_spotify.json").read_bytes()
    with httpx.Client() as client, respx.mock:
        respx.get(url__regex=r"https://api\.lever\.co/v0/postings/acme-robotics.*").mock(
            return_value=httpx.Response(200, content=lever))
        respx.get(url__regex=r".*").mock(return_value=httpx.Response(404))
        found = yc_mod.resolve(YC[1], client)
        assert found.slug == "lever:acme-robotics" and found.found_via == "yc" and found.tier == 2
        assert found.country_hq == "FR" and found.domain == "acme-robotics.io" and found.last_job_count == 2
    with httpx.Client() as client, respx.mock:
        respx.get(url__regex=r".*").mock(return_value=httpx.Response(404))
        assert yc_mod.resolve(YC[1], client) is None


def test_discover_skips_non_hiring_and_known_boards():
    lever = (ATS_FIX / "lever_spotify.json").read_bytes()
    with httpx.Client() as client, respx.mock:
        respx.get(url__regex=r"https://api\.lever\.co/.*").mock(return_value=httpx.Response(200, content=lever))
        respx.get(url__regex=r".*").mock(return_value=httpx.Response(404))
        found = yc_mod.discover(YC, client, known={"lever:circuithub"})
    assert [c.slug for c in found] == ["lever:acme-robotics"]  # dormant not probed, circuithub already known


def test_merge_keeps_run_stats_and_upgrades_seed_rows():
    old = Company(slug="greenhouse:datadog", name="Datadog", ats="greenhouse", board="datadog",
                  found_via="yc", tier=2, last_ok="2026-10-12T00:00:00Z", last_job_count=40)
    new = Company(slug="greenhouse:datadog", name="Datadog", ats="greenhouse", board="datadog",
                  tier=1, found_via="manual")
    out = build_mod.merge([old], [new])
    assert len(out) == 1 and out[0].found_via == "manual" and out[0].tier == 1
    assert out[0].last_job_count == 40 and out[0].last_ok


def test_csv_round_trip_is_sorted_and_lossless(tmp_path):
    cs = [Company(slug="b:x", name="B, Inc", ats="lever", board="x", sponsor_uk=True, last_job_count=3),
          Company(slug="a:y", name="A", ats="ashby", board="y", country_hq="FR")]
    p = tmp_path / "companies.csv"
    write_companies(p, cs)
    back = read_companies(p)
    assert [c.slug for c in back] == ["a:y", "b:x"]
    assert back[1] == cs[0] and back[0] == cs[1]
    assert read_companies(tmp_path / "missing.csv") == []


def test_counts_by_ats_and_found_via():
    cs = [Company(slug="a", name="a", ats="lever", board="a", found_via="yc"),
          Company(slug="b", name="b", ats="lever", board="b", found_via="manual"),
          Company(slug="c", name="c", ats="ashby", board="c", found_via="yc")]
    c = build_mod.counts(cs)
    assert c == {"ats": {"ashby": 1, "lever": 2}, "found_via": {"manual": 1, "yc": 2}}
    text = build_mod.format_counts(cs)
    assert "3 boards" in text and "ats lever: 2" in text and "found_via yc: 2" in text


def test_build_writes_only_verified_seed_boards(tmp_path, capsys):
    seed = tmp_path / "seed.csv"
    seed.write_text("ats,board,name,country_hq\nlever,good,Good,FR\nlever,bad,Bad,FR\n", encoding="utf-8")
    lever = (ATS_FIX / "lever_spotify.json").read_bytes()
    out = tmp_path / "companies.csv"
    with respx.mock:
        respx.get(url__regex=r"https://api\.lever\.co/v0/postings/good.*").mock(return_value=httpx.Response(200, content=lever))
        respx.get(url__regex=r"https://api\.lever\.co/v0/postings/bad.*").mock(return_value=httpx.Response(404))
        build_mod.build(out, use_yc=False, seed_path=seed)
    rows = read_companies(out)
    assert [c.slug for c in rows] == ["lever:good"] and rows[0].last_job_count == 2
    assert "ats lever: 1" in capsys.readouterr().out


@pytest.mark.live
def test_live_yc_oss_lists_companies_and_seed_boards_answer():
    with httpx.Client(timeout=60, follow_redirects=True) as client:
        assert len(yc_mod.fetch_yc(client)) > 1000
        ok, _ = seed_mod.verify_seed(seed_mod.load_seed()[:3], client)
    assert ok
