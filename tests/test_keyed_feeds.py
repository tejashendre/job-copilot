"""Offline tests for the keyed feeds. Fixtures in tests/fixtures/feeds/ are hand-written from each provider's
documented response shape (no key was available when they were made); `live` tests skip without a key."""

from __future__ import annotations

import json
import os
from pathlib import Path

import httpx
import pytest
import respx

from jobcopilot.collect.common import BoardError
from jobcopilot.collect.feeds import KEYED_FEEDS, adzuna, fetch_keyed, france_travail, nav_no, reed
from jobcopilot.collect.feeds.france_travail import TOKEN_URL, TokenCache
from jobcopilot.models import DESCRIPTION_LIMIT, Ats, Job

FIX = Path(__file__).parent / "fixtures" / "feeds"
ENV = {"REED_API_KEY": "rk", "ADZUNA_APP_ID": "aid", "ADZUNA_APP_KEY": "akey",
       "FRANCE_TRAVAIL_CLIENT_ID": "cid", "FRANCE_TRAVAIL_CLIENT_SECRET": "csec",
       "FRANCE_TRAVAIL_SCOPE": "api_offresdemploiv2 o2dsoffre", "NAV_FEED_TOKEN": "navtok"}
FT_URL = france_travail.URL
NAV_ENTRY = r"https://pam-stilling-feed\.nav\.no/api/v1/feedentry/.*"


@pytest.fixture(autouse=True)
def nav_cursor(tmp_path, monkeypatch):
    """The NAV cursor is run state; tests keep it out of the repository's data/ folder."""
    path = tmp_path / "nav_no_cursor.txt"
    monkeypatch.setattr(nav_no, "CURSOR_FILE", path)
    return path


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def mock_all(mock):
    mock.get(reed.URL).mock(return_value=httpx.Response(200, json=load("reed.json")))
    mock.get(url__regex=r"https://api\.adzuna\.com/.*").mock(return_value=httpx.Response(200, json=load("adzuna.json")))
    mock.post(TOKEN_URL).mock(return_value=httpx.Response(200, json=load("france_travail_token.json")))
    mock.get(FT_URL).mock(return_value=httpx.Response(200, json=load("france_travail.json")))
    mock.get(nav_no.FEED_URL).mock(return_value=httpx.Response(200, json=load("nav_no_feed.json")))
    mock.get(url__regex=NAV_ENTRY).mock(return_value=httpx.Response(200, json=load("nav_no_entry.json")))


def test_four_keyed_feeds_registered():
    assert set(KEYED_FEEDS) == {"reed", "adzuna", "france_travail", "nav_no"}


def test_every_feed_yields_valid_jobs(monkeypatch):
    monkeypatch.setattr(adzuna, "COUNTRIES", ["GB"])  # the mock returns the same ads for every country
    with respx.mock(assert_all_called=False) as m:
        mock_all(m)
        result = fetch_keyed(env=ENV)
    assert result.skipped == [] and result.failed == []
    assert sorted(result.ok) == sorted(KEYED_FEEDS)
    for j in result.jobs:
        assert isinstance(j, Job) and j.ats == Ats.FEED.value
        assert j.board in KEYED_FEEDS and j.title and j.external_id
        assert j.url.startswith("http") and len(j.description) <= DESCRIPTION_LIMIT
        assert "<" not in j.description
    assert len({j.id for j in result.jobs}) == len(result.jobs)


def test_missing_keys_skip_and_report_never_raise():
    with respx.mock(assert_all_called=False) as m:
        mock_all(m)
        result = fetch_keyed(env={})
        assert not m.calls, "no request is made without a key"
    assert result.jobs == [] and result.failed == [] and result.ok == []
    assert len(result.skipped) == 4
    assert "reed: missing REED_API_KEY" in result.skipped
    assert "adzuna: missing ADZUNA_APP_ID, ADZUNA_APP_KEY" in result.skipped


def test_partial_keys_only_run_configured_feeds():
    with respx.mock(assert_all_called=False) as m:
        mock_all(m)
        result = fetch_keyed(env={"REED_API_KEY": "rk"})
    assert result.ok == ["reed"] and len(result.skipped) == 3


def test_empty_key_counts_as_missing():
    assert fetch_keyed(env={"REED_API_KEY": "  "}, names=["reed"]).skipped == ["reed: missing REED_API_KEY"]


def test_failure_is_reported_as_failed_not_skipped():
    with respx.mock(assert_all_called=False) as m:
        m.get(reed.URL).mock(return_value=httpx.Response(500))
        result = fetch_keyed(env=ENV, names=["reed"])
    assert result.jobs == [] and result.skipped == [] and result.failed and result.failed[0].startswith("reed:")


def test_reed_basic_auth_dates_and_salary():
    with respx.mock(assert_all_called=False) as m:
        route = m.get(reed.URL).mock(return_value=httpx.Response(200, json=load("reed.json")))
        known, unknown = reed.fetch(env=ENV)
    auth = route.calls[0].request.headers["authorization"]
    import base64
    assert base64.b64decode(auth.split()[1]).decode() == "rk:", "key is the username, password empty"
    assert known.posted_at == "2026-10-12" and known.country == "GB"
    assert (known.salary_min, known.salary_max, known.salary_currency) == (35000.0, 45000.0, "GBP")
    assert unknown.salary_min is None and unknown.salary_currency == ""


def test_adzuna_params_countries_and_predicted_salary_dropped():
    with respx.mock(assert_all_called=False) as m:
        route = m.get(url__regex=r"https://api\.adzuna\.com/.*").mock(
            return_value=httpx.Response(200, json=load("adzuna.json")))
        jobs = adzuna.fetch(env=ENV, countries=["GB", "DE"], pause_s=0)
    assert route.call_count == 2
    q = route.calls[0].request.url
    assert q.params["app_id"] == "aid" and q.params["app_key"] == "akey" and "/jobs/gb/search/1" in str(q)
    assert "/jobs/de/search/1" in str(route.calls[1].request.url)
    real, predicted = jobs[0], jobs[1]
    assert (real.salary_min, real.salary_max, real.salary_currency, real.salary_period) == (50000.0, 60000.0, "GBP", "year")
    assert predicted.salary_min is None and predicted.salary_currency == "", "predicted salary is not a real figure"
    assert real.country == "GB" and jobs[2].country == "DE"
    assert len(adzuna.COUNTRIES) == 15


def test_france_travail_token_flow_and_refresh():
    clock = [0.0]
    cache = TokenCache(clock=lambda: clock[0])
    with respx.mock(assert_all_called=False) as m:
        tok = m.post(TOKEN_URL).mock(return_value=httpx.Response(200, json=load("france_travail_token.json")))
        m.get(FT_URL).mock(return_value=httpx.Response(200, json=load("france_travail.json")))
        jobs = france_travail.fetch(env=ENV, tokens=cache, max_pages=1)
        assert tok.call_count == 1
        body = tok.calls[0].request.content.decode()
        assert "grant_type=client_credentials" in body and "client_id=cid" in body and "scope=api_offresdemploiv2" in body
        search = m.calls[-1].request
        assert search.headers["authorization"] == "Bearer fixture-token-1"
        clock[0] = 100.0
        france_travail.fetch(env=ENV, tokens=cache, max_pages=1)
        assert tok.call_count == 1, "token reused while valid"
        clock[0] = 1480.0  # inside the 30 s refresh margin of expires_in=1499
        france_travail.fetch(env=ENV, tokens=cache, max_pages=1)
        assert tok.call_count == 2, "token refreshed near expiry"
    assert jobs[0].country == "FR" and jobs[0].posted_at == "2026-10-12" and jobs[0].company == "Exemple SAS"
    assert jobs[1].company == "" and jobs[1].url.endswith("/900BBBB"), "unknown stays empty, URL falls back"


def test_france_travail_handles_204_and_206_and_bad_token():
    with respx.mock(assert_all_called=False) as m:
        m.post(TOKEN_URL).mock(return_value=httpx.Response(200, json=load("france_travail_token.json")))
        m.get(FT_URL).mock(return_value=httpx.Response(204))
        assert france_travail.fetch(env=ENV) == []
    with respx.mock(assert_all_called=False) as m:
        m.post(TOKEN_URL).mock(return_value=httpx.Response(200, json=load("france_travail_token.json")))
        route = m.get(FT_URL).mock(return_value=httpx.Response(206, json=load("france_travail.json")))
        france_travail.fetch(env=ENV, max_pages=2, pause_s=0)
        assert route.call_count == 1, "a short 206 page is the last page"
    with respx.mock(assert_all_called=False) as m:
        m.post(TOKEN_URL).mock(return_value=httpx.Response(401))
        with pytest.raises(BoardError):
            france_travail.fetch(env=ENV)


def test_nav_drops_inactive_and_never_exposes_contacts():
    with respx.mock(assert_all_called=False) as m:
        m.get(nav_no.FEED_URL).mock(return_value=httpx.Response(200, json=load("nav_no_feed.json")))
        entry = m.get(url__regex=NAV_ENTRY).mock(return_value=httpx.Response(200, json=load("nav_no_entry.json")))
        jobs = nav_no.fetch(env=ENV, pause_s=0)
        assert m.calls[0].request.headers["authorization"] == "Bearer navtok"
    assert len(jobs) == 1 and entry.call_count == 1, "the INACTIVE ad is not even fetched"
    j = jobs[0]
    assert j.company == "Eksempel AS" and j.country == "NO" and j.location_raw == "Oslo, OSLO"
    blob = json.dumps(j.to_dict())
    assert "kari" not in blob.lower() and "example.invalid" not in blob and "00000000" not in blob


def test_nav_entry_turned_inactive_is_dropped():
    entry = dict(load("nav_no_entry.json"), status="INACTIVE")
    with respx.mock(assert_all_called=False) as m:
        m.get(nav_no.FEED_URL).mock(return_value=httpx.Response(200, json=load("nav_no_feed.json")))
        m.get(url__regex=NAV_ENTRY).mock(return_value=httpx.Response(200, json=entry))
        assert nav_no.fetch(env=ENV, pause_s=0) == []


@pytest.mark.parametrize("name", sorted(KEYED_FEEDS))
@pytest.mark.parametrize("status", [401, 429, 500])
def test_http_error_raises_board_error(name, status):
    with respx.mock(assert_all_called=False) as m:
        m.route().mock(return_value=httpx.Response(status))
        with pytest.raises(BoardError):
            KEYED_FEEDS[name](env=ENV)


@pytest.mark.parametrize("name", sorted(KEYED_FEEDS))
def test_wrong_shape_raises(name):
    with respx.mock(assert_all_called=False) as m:
        m.post(TOKEN_URL).mock(return_value=httpx.Response(200, json=load("france_travail_token.json")))
        m.route().mock(return_value=httpx.Response(200, json={"unexpected": True}))
        with pytest.raises(BoardError):
            KEYED_FEEDS[name](env=ENV)


@pytest.mark.parametrize("name", sorted(KEYED_FEEDS))
def test_timeout_raises_board_error(name):
    with respx.mock(assert_all_called=False) as m:
        m.route().mock(side_effect=httpx.ReadTimeout("slow"))
        with pytest.raises(BoardError):
            KEYED_FEEDS[name](env=ENV)


def test_no_key_in_error_text():
    with respx.mock(assert_all_called=False) as m:
        m.get(reed.URL).mock(return_value=httpx.Response(401))
        with pytest.raises(BoardError) as exc:
            reed.fetch(env=ENV)
    assert "rk" not in str(exc.value).replace("reed", "")


NEEDS = {"reed": ["REED_API_KEY"], "adzuna": ["ADZUNA_APP_ID", "ADZUNA_APP_KEY"],
         "france_travail": ["FRANCE_TRAVAIL_CLIENT_ID", "FRANCE_TRAVAIL_CLIENT_SECRET", "FRANCE_TRAVAIL_SCOPE"],
         "nav_no": ["NAV_FEED_TOKEN"]}


@pytest.mark.live
@pytest.mark.parametrize("name", sorted(NEEDS))
def test_live_keyed_feed(name):
    if not all(os.environ.get(n) for n in NEEDS[name]):
        pytest.skip(f"{', '.join(NEEDS[name])} not set")
    kwargs = {"countries": ["GB"]} if name == "adzuna" else {}
    jobs = KEYED_FEEDS[name](**kwargs)
    assert jobs and all(j.title and j.url.startswith("http") for j in jobs)


def test_nav_rotated_token_is_refreshed_from_the_public_token_page():
    fresh = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ4In0.c2lnbmF0dXJl"
    with respx.mock(assert_all_called=False) as m:
        feed = m.get(nav_no.FEED_URL).mock(side_effect=[
            httpx.Response(401), httpx.Response(200, json=load("nav_no_feed.json"))])
        m.get(nav_no.PUBLIC_TOKEN_URL).mock(
            return_value=httpx.Response(200, text=f"Current public token for Nav Job Vacancy Feed:\n{fresh}\n"))
        m.get(url__regex=NAV_ENTRY).mock(return_value=httpx.Response(200, json=load("nav_no_entry.json")))
        jobs = nav_no.fetch(env=ENV, pause_s=0)
    assert len(jobs) == 1 and feed.call_count == 2
    assert feed.calls[1].request.headers["authorization"] == f"Bearer {fresh}"


def test_nav_public_token_page_without_a_token_fails_the_feed():
    with respx.mock(assert_all_called=False) as m:
        m.get(nav_no.FEED_URL).mock(return_value=httpx.Response(401))
        m.get(nav_no.PUBLIC_TOKEN_URL).mock(return_value=httpx.Response(200, text="maintenance"))
        with pytest.raises(BoardError):
            nav_no.fetch(env=ENV, pause_s=0)


def test_nav_first_run_starts_at_the_newest_page_and_saves_a_cursor(nav_cursor):
    with respx.mock(assert_all_called=False) as m:
        feed = m.get(nav_no.FEED_URL).mock(return_value=httpx.Response(
            200, json=dict(load("nav_no_feed.json"), feed_url="/api/v1/feed/newest")))
        m.get(url__regex=NAV_ENTRY).mock(return_value=httpx.Response(200, json=load("nav_no_entry.json")))
        nav_no.fetch(env=ENV, pause_s=0)
    assert feed.calls[0].request.url.params["last"] == "true"
    assert nav_cursor.read_text().strip() == nav_no.FEED_URL + "/newest"


def test_nav_reads_forward_from_the_cursor_and_follows_relative_next_urls(nav_cursor):
    nav_cursor.write_text(nav_no.FEED_URL + "/page1" + chr(10))
    empty = {"items": [], "next_url": None, "feed_url": "/api/v1/feed/page2"}
    with respx.mock(assert_all_called=False) as m:
        p1 = m.get(nav_no.FEED_URL + "/page1").mock(return_value=httpx.Response(
            200, json=dict(load("nav_no_feed.json"), next_url="/api/v1/feed/page2", feed_url="/api/v1/feed/page1")))
        p2 = m.get(nav_no.FEED_URL + "/page2").mock(return_value=httpx.Response(200, json=empty))
        m.get(url__regex=NAV_ENTRY).mock(return_value=httpx.Response(200, json=load("nav_no_entry.json")))
        jobs = nav_no.fetch(env=ENV, pause_s=0)
    assert len(jobs) == 1 and p1.call_count == 1 and p2.call_count == 1
    assert nav_cursor.read_text().strip() == nav_no.FEED_URL + "/page2"


def test_nav_ignores_a_cursor_that_is_not_a_feed_url(nav_cursor):
    nav_cursor.write_text("https://example.invalid/elsewhere" + chr(10))
    with respx.mock(assert_all_called=False) as m:
        feed = m.get(nav_no.FEED_URL).mock(return_value=httpx.Response(200, json=load("nav_no_feed.json")))
        m.get(url__regex=NAV_ENTRY).mock(return_value=httpx.Response(200, json=load("nav_no_entry.json")))
        nav_no.fetch(env=ENV, pause_s=0)
    assert feed.calls[0].request.url.params["last"] == "true"


def test_nav_live_entry_shape_with_ad_content():
    with respx.mock(assert_all_called=False) as m:
        m.get(nav_no.FEED_URL).mock(return_value=httpx.Response(200, json=load("nav_no_feed.json")))
        m.get(url__regex=NAV_ENTRY).mock(return_value=httpx.Response(200, json=load("nav_no_entry_live.json")))
        jobs = nav_no.fetch(env=ENV, pause_s=0)
    j = jobs[0]
    assert (j.title, j.company, j.location_raw, j.employment_type) == ("Data Analyst", "Eksempel Analyse AS",
                                                                      "BERGEN, VESTLAND", "Heltid")
    assert j.posted_at == "2026-11-18" and "operations team" in j.description
    blob = json.dumps(j.to_dict()).lower()
    assert "ola" not in blob and "example.invalid" not in blob and "00000000" not in blob
