"""Offline tests for slice 1.15: company names from the board page title. Live check: -m live."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx

from jobcopilot.models import Company
from jobcopilot.registry import names
from jobcopilot.registry.store import read_companies, write_companies

FIX = Path(__file__).parent / "fixtures" / "names"


def _page(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("ats,fixture,expected", [
    ("ashby", "ashby_ramp.html", "Ramp"),
    ("ashby", "ashby_unknown.html", ""),
    ("lever", "lever_spotify.html", "Spotify"),
    ("lever", "lever_notfound.html", ""),
])
def test_name_from_page(ats, fixture, expected):
    assert names.name_from_page(ats, _page(fixture)) == expected


def test_name_from_page_edge_cases():
    assert names.name_from_page("ashby", "<title>Caf&eacute; &amp; Co Jobs</title>") == "Café & Co"
    assert names.name_from_page("ashby", "<title>A " + chr(0x2014) + " B Jobs</title>") == "A - B"
    assert names.name_from_page("ashby", "no title here") == ""
    assert names.name_from_page("ashby", "<title>" + "x" * 90 + " Jobs</title>") == ""
    assert names.name_from_page("greenhouse", "<title>Stripe</title>") == ""


def _co(ats, board, name=None):
    return Company(slug=f"{ats}:{board}", name=board if name is None else name, ats=ats, board=board)


@respx.mock
def test_fill_names_counts_and_never_guesses():
    respx.get("https://jobs.ashbyhq.com/ramp").respond(200, text=_page("ashby_ramp.html"))
    respx.get("https://jobs.ashbyhq.com/ghost").respond(200, text=_page("ashby_unknown.html"))
    respx.get("https://jobs.ashbyhq.com/busy").respond(429)
    respx.get("https://jobs.lever.co/spotify").respond(200, text=_page("lever_spotify.html"))
    respx.get("https://jobs.lever.co/gone").respond(404, text=_page("lever_notfound.html"))
    cos = [_co("ashby", "ramp"), _co("ashby", "ghost"), _co("ashby", "busy"), _co("lever", "spotify"),
           _co("lever", "gone"), _co("ashby", "named", "Already Named Inc"), _co("greenhouse", "stripe")]
    before = names.token_named(cos)
    with httpx.Client() as client:
        counts = names.fill_names(cos, client)
    assert before == {"ashby": 3, "lever": 2}
    assert counts == {"tried": 5, "filled": 2, "no_name": 2, "unreadable": 1}
    by = {c.board: c.name for c in cos}
    assert by["ramp"] == "Ramp" and by["spotify"] == "Spotify"
    assert by["ghost"] == "ghost" and by["busy"] == "busy" and by["gone"] == "gone"  # unchanged, not guessed
    assert by["named"] == "Already Named Inc" and by["stripe"] == "stripe"  # not touched, not fetched
    assert names.token_named(cos) == {"ashby": 2, "lever": 1}


@respx.mock
def test_build_rewrites_file_and_reports_before_after(tmp_path):
    respx.get("https://jobs.ashbyhq.com/ramp").respond(200, text=_page("ashby_ramp.html"))
    path = tmp_path / "companies.csv"
    write_companies(path, [_co("ashby", "ramp"), _co("greenhouse", "stripe")])
    lines = names.build(path)
    assert "before: 1" in lines[0] and "filled 1" in lines[1] and "after: 0" in lines[2]
    assert {c.board: c.name for c in read_companies(path)} == {"ramp": "Ramp", "stripe": "stripe"}


@pytest.mark.live
def test_live_pages():
    with httpx.Client(follow_redirects=True) as client:
        assert names.fetch_name(_co("ashby", "ramp"), client) == "Ramp"
        assert names.fetch_name(_co("lever", "spotify"), client) == "Spotify"
