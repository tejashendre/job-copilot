"""Fixes from the first real shortlist runs (15 Nov 2026): market leaks, misparsed years, entity titles,
dead boards, remote roles, the label evaluation, the digest and the follow-up page."""

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from jobcopilot import config, notify
from jobcopilot.collect import runner
from jobcopilot.enrich.location import location_to_country
from jobcopilot.enrich.requirements import years_asked
from jobcopilot.match.s0 import S0Rules
from jobcopilot.models import Company, Job, job_id
from jobcopilot.registry.store import write_companies
from jobcopilot.shortlist import build as sb
from jobcopilot.shortlist import evaluate
from jobcopilot.shortlist.rules import APPLY_NOW, REVIEW

NOW = datetime(2026, 11, 15, 6, 0, tzinfo=timezone.utc)
DUTIES = ("You will run customer discovery with stakeholders, scope AI prototypes and demos, integrate them "
          "with APIs, drive adoption and measure the business value (ROI).")


# Places that used to stay unknown and so passed the market rule.

@pytest.mark.parametrize("location, iso", [
    ("Hong Kong", "HK"), ("Taipei, Taiwan", "TW"), ("Tokyo, Japan", "JP"), ("Seoul, Korea", "KR"),
    ("Manila, Philippines", "PH"), ("Pasig, Philippines", "PH"), ("Mexico City", "MX"), ("Bengaluru", "IN"),
    ("Tel Aviv", "IL"), ("Dubai", "AE"), ("Sandton, Gauteng, South Africa", "ZA"), ("Vietnam", "VN"),
    ("Berlin", "DE"), ("Paris, France", "FR"), ("Remote - Latin America", ""), ("Remote", ""), ("Global", "")])
def test_places_outside_the_markets_get_a_country(location, iso):
    assert location_to_country(location) == iso


def test_a_job_in_an_unlisted_market_is_now_dropped_by_s0_and_europe_still_passes():
    s0 = S0Rules(today=NOW.date())

    def j(loc):
        return Job(id=loc, ats="greenhouse", board="b", external_id=loc, company="A", title="Implementation Consultant",
                   url="https://x/1", location_raw=loc, country=location_to_country(loc), first_seen="2026-11-10")

    assert s0.reason(j("Hong Kong")).startswith("market")
    assert s0.reason(j("Bengaluru")) == ""                    # India switched on by the owner, 18 Nov 2026
    assert s0.reason(j("Munich, Germany")) == ""
    assert s0.reason(j("Remote")) == ""                        # unknown still never drops


# Years: the employer describing itself is not a requirement.

@pytest.mark.parametrize("text, years", [
    ("With over 25 years of experience and a team of 5,000 professionals, we are a leader.", None),
    ("A leader in payments with over 35 years of experience.", None),
    ("You bring 3+ years of experience in implementation.", 3),
    ("At least 10 years of experience in consulting.", 10)])
def test_years_above_fifteen_are_not_a_requirement(text, years):
    assert years_asked(text) == years


# Titles and company names with HTML entities; boards that keep failing.

def test_entities_in_a_title_are_decoded_when_a_board_is_read(tmp_path):
    co = Company(slug="greenhouse:acme", name="R&#38;D Partners", ats="greenhouse", board="acme", tier=1)
    write_companies(tmp_path / "companies.csv", [co])
    runner.save_jobs(tmp_path / "jobs_live.jsonl", [])
    fresh = Job(id=job_id("greenhouse", "acme", "1"), ats="greenhouse", board="acme", external_id="1",
                company="R&#38;D Partners", title="Data &#38; AI Consultant &amp; Analyst", url="https://x/1")
    runner.run(tmp_path, now=NOW, fetch=lambda ats, board, client: [fresh], sleep=lambda s: None, demote_after_days=60)
    got = runner.load_jobs(tmp_path / "jobs_live.jsonl")[0]
    assert got.title == "Data & AI Consultant & Analyst"


def test_a_board_that_keeps_failing_backs_off_and_one_success_brings_it_back():
    dead = Company(slug="greenhouse:gone", name="Gone", ats="greenhouse", board="gone", tier=1,
                   consecutive_failures=runner.FAILURE_BACKOFF_AFTER)
    days = [runner.in_rotation(dead, NOW + timedelta(days=d)) for d in range(runner.FAILURE_BACKOFF_DAYS)]
    assert sum(days) == 1                                       # one retry in the back-off window
    dead.consecutive_failures = runner.FAILURE_BACKOFF_AFTER - 1
    assert runner.in_rotation(dead, NOW)                        # tier 1 below the limit: every run
    dead.consecutive_failures = 0
    assert all(runner.in_rotation(dead, NOW + timedelta(days=d)) for d in range(7))


# Remote roles with no country.

@pytest.mark.parametrize("country, location, remote, place", [
    ("DE", "Berlin", "", "DE"), ("US", "Remote", "remote", ""), ("", "Remote - EMEA", "remote", sb.REMOTE),
    ("", "Remote, Europe", "", sb.REMOTE), ("", "Remote", "remote", sb.REMOTE), ("", "Remote job", "", sb.REMOTE),
    ("", "Global", "remote", sb.REMOTE), ("", "Remote - Latin America", "remote", ""), ("", "Remote US", "remote", ""),
    ("", "2 Locations", "", ""), ("", "", "", "")])
def test_europe_place(country, location, remote, place):
    prefs = config.preferences()
    region = sb.region_pattern(prefs["remote"]["accept_region_terms"])
    assert sb.europe_place(country, location, remote, set(prefs["markets"]["europe"]), region) == place


def _row(i, **kw):
    base = {"id": i, "title": "Implementation Consultant", "company": f"Co {i}", "country": "DE", "visa": "OPEN",
            "description": DUTIES, "location_raw": "Berlin", "remote": "", "url": f"https://x/{i}",
            "first_seen": "2026-11-15T05:00:00+00:00"}
    base.update(kw)
    return base


def test_remote_role_is_in_the_view_with_a_question_about_the_region():
    v = sb.view([_row("r", country="", location_raw="Remote - EMEA", remote="remote", visa="CHECK")])
    (j, a), = v["assessed"]
    assert j["country"] == sb.REMOTE and a.klass == REVIEW
    assert any("hiring region" in q for q in a.questions)


# Evaluation against labels: latest label per job, counts with their sample size.

def test_evaluation_counts_precision_recall_and_misses():
    jobs = [_row("good"), _row("good2", company="B"), _row("bad", title="Tax Accountant", description="Bookkeeping."),
            _row("shown_no", company="C")]
    labels = {"good": {"label": "apply", "tags": "my_lane"}, "good2": {"label": "maybe", "tags": ""},
              "bad": {"label": "no", "tags": "not_my_field"}, "shown_no": {"label": "no", "tags": "location_visa"},
              "closed": {"label": "apply", "tags": ""}}
    r = evaluate.evaluate(jobs, labels)
    assert (r["labels"], r["in_view"], r["not_in_view"]) == (5, 4, 1)
    assert (r["shown"], r["shown_relevant"], r["relevant"]) == (3, 2, 2)
    assert [x["id"] for x in r["wrongly_shown"]] == ["shown_no"]
    assert [x["id"] for x in r["eligibility_errors"]] == ["shown_no"]     # refused for visa, yet APPLY NOW
    text = evaluate.report(r)
    assert "2 relevant of 3 shown" in text and "counts, not accuracy" in text and "\u2014" not in text


def test_evaluation_reads_only_labelled_jobs_from_the_working_file(tmp_path):
    (tmp_path / "jobs_live.jsonl").write_text("\n".join(json.dumps(j) for j in [_row("a"), _row("b"), _row("c")]),
                                              encoding="utf-8")
    assert [j["id"] for j in evaluate.labelled_jobs(tmp_path, {"b"})] == ["b"]
    assert "no labelled job to compare" in evaluate.run(tmp_path, {})


# Visa rules going stale.

def test_visa_rules_status_warns_before_and_after_the_ninety_days():
    checked = min(str(r["checked_on"]) for r in config.visa_rules())
    day = datetime.fromisoformat(checked)
    assert sb.visa_rules_status((day + timedelta(days=10)).date().isoformat())["warning"] == ""
    soon = sb.visa_rules_status((day + timedelta(days=80)).date().isoformat())
    assert soon["soon"] and "going stale" in soon["warning"]
    late = sb.visa_rules_status((day + timedelta(days=120)).date().isoformat())
    assert late["stale"] and "now stale" in late["warning"]


# The digest goes to the owner's own chat, and only when switched on and configured.

def test_notify_sends_nothing_without_the_environment(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    assert notify.send("hello").startswith("not sent")


def test_notify_posts_to_telegram_and_never_raises(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    seen = {}

    def handler(request):
        seen["url"], seen["body"] = str(request.url), request.content.decode()
        return httpx.Response(200, json={"ok": True})

    assert notify.send("x" * 5000, client=httpx.Client(transport=httpx.MockTransport(handler))) == "sent"
    assert "bot123:abc/sendMessage" in seen["url"] and "chat_id=42" in seen["body"]
    assert len(seen["body"]) < 4096

    def down(request):
        raise httpx.ConnectError("no network")

    assert notify.send("hello", client=httpx.Client(transport=httpx.MockTransport(down))).startswith("not sent")
    refused = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403)))
    assert notify.send("hello", client=refused) == "not sent: Telegram answered HTTP 403"


def test_digest_lists_counts_and_todays_new_jobs(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBCOPILOT_SITE_URL", "https://jobs.example")
    monkeypatch.setenv("JOBCOPILOT_EVENTS_PATH", str(tmp_path / "events.jsonl"))
    jobs = [_row("new"), _row("old", company="Old Co", first_seen="2026-11-01T05:00:00+00:00")]
    (tmp_path / "site_jobs.jsonl").write_text("\n".join(json.dumps(j) for j in jobs), encoding="utf-8")
    text = notify.digest(tmp_path, "2026-11-15")
    assert "2 roles on the shortlist in every market, 2 APPLY NOW, 1 new today" in text
    assert "Co new" in text and "Old Co" not in text
    assert "https://jobs.example/jobs/new/pack?back=" in text and "https://x/new" not in text
