"""Learned ranking (match/learn.py), the purge of old jobs (S0 age rule) and their pipeline wiring."""

from __future__ import annotations

import csv
import json
from datetime import date, datetime, timezone

import httpx
import pytest

from jobcopilot import config, pipeline
from jobcopilot.collect import runner
from jobcopilot.match import S0Rules, learn
from jobcopilot.match.learn import Example, Learned
from jobcopilot.models import Company, Job, job_id
from jobcopilot.registry.store import read_companies, write_companies
from jobcopilot.site import store

NOW = datetime(2026, 11, 12, 6, 0, tzinfo=timezone.utc)


def ex(title, kind, tags=(), company="Acme", jid=""):
    return Example(jid or title, title, company, kind, frozenset(tags))


def job(title, company="Other", **kw):
    return Job(id=job_id("greenhouse", company, title), ats="greenhouse", board=company.lower(), external_id=title,
               company=company, title=title, url="https://example.test/x", **kw)


@pytest.mark.parametrize("title, words", [
    ("Senior Data Scientist (f/m/x)", {"data", "scientist"}),
    ("Founding Enterprise AE | France", {"founding", "enterprise", "ae"}),   # capitals keep a 2-letter word
    ("Head of Data Science", {"data", "science"}),                           # "of" and level words go
    ("Sr. Forward Deployed Engineer - Public Sector", {"forward", "deployed", "engineer", "public", "sector"}),
])
def test_title_words(title, words):
    assert learn.title_words(title) == words


def test_role_no_demotes_the_same_role_and_leaves_others_alone():
    lrn = Learned([ex("Senior Data Scientist", "no", ["not_my_field", "too_senior"])], {})
    assert lrn.delta(job("Data Scientist")) == pytest.approx(-0.30)
    assert lrn.delta(job("Data Scientist, Forecasting")) == pytest.approx(-0.30 * 2 / 3)
    assert lrn.delta(job("Data Analyst")) == 0.0          # one word in three shared: below the floor
    assert lrn.delta(job("Customer Success Manager")) == 0.0
    assert (lrn.boosted, lrn.demoted) == (0, 2)


@pytest.mark.parametrize("tags", [["language"], ["too_senior", "skills_gap"], ["location_visa", "pay"], []])
def test_a_no_for_a_soft_reason_never_demotes_the_role(tags):
    """Language, visa, pay, level and missing skills say nothing about the role (owner's rule: soft
    requirements never block a job; here they do not even lower similar roles)."""
    lrn = Learned([ex("Customer Success Manager", "no", tags)], {})
    assert lrn.delta(job("Customer Success Manager")) == 0.0


def test_liked_roles_are_boosted_and_maybe_counts_half():
    lrn = Learned([ex("Revenue Operations", "apply", ["my_lane"]), ex("Solutions Architect", "maybe"),
                   ex("Partner Manager", "saved"), ex("Talent Sourcer", "maybe", ["not_my_field"])], {})
    assert lrn.delta(job("Revenue Operations Specialist")) == pytest.approx(0.15 * 2 / 3)
    assert lrn.delta(job("Solutions Architect")) == pytest.approx(0.075)
    assert lrn.delta(job("Partner Manager")) == pytest.approx(0.075)
    assert lrn.delta(job("Talent Sourcer")) == 0.0        # a maybe that also says "not my field" teaches nothing


def test_company_tags_move_the_whole_company():
    lrn = Learned([ex("Facility Manager", "no", ["company"], company="Picnic"),
                   ex("Consulting Manager", "no", ["language", "great_company"], company="Good  Co")], {})
    assert lrn.delta(job("Anything Else", company="picnic")) == pytest.approx(-0.30)
    assert lrn.delta(job("Anything Else", company="Good Co")) == pytest.approx(0.10)


def test_level_penalty_follows_the_share_of_too_senior_labels():
    labelled = [ex(f"Senior Role {c}", "no", ["too_senior"]) for c in "abc"] + [ex("Senior Role d", "maybe")]
    lrn = Learned(labelled + [ex("Director Thing", "no", ["too_senior"])], {})
    assert lrn.level_penalty == {"senior": 0.15}          # 3 of 4; one executive label is below min_level_labels
    assert lrn.delta(job("Senior Unrelated Planner")) == pytest.approx(-0.15)
    assert lrn.delta(job("Unrelated Planner")) == 0.0
    assert Learned(labelled[:2], {}).level_penalty == {}


def test_switched_off_or_empty_changes_nothing():
    off = Learned([ex("Data Scientist", "no", ["not_my_field"])], {"enabled": False})
    assert off.delta(job("Data Scientist")) == 0.0 and "switched off" in off.summary()
    assert Learned([], {}).delta(job("Data Scientist")) == 0.0
    assert Learned([], {}).summary() == "no labels or decisions yet"


def test_read_examples_latest_label_then_decision_and_old_events_found_in_site_file(tmp_path):
    labels = tmp_path / "labels.csv"
    with labels.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=store.LABEL_COLUMNS)
        w.writeheader()
        w.writerow({"job_id": "a", "label": "apply", "title": "Role A", "company": "Co", "reason": "x"})
        w.writerow({"job_id": "a", "label": "no", "title": "Role A", "company": "Co", "tags": "",
                    "reason": "Engineering / coding job; my note"})        # early row: chips in the reason only
        w.writerow({"job_id": "b", "label": "maybe", "title": "Role B", "company": "Co", "tags": "good_stretch"})
    events = tmp_path / "events.jsonl"
    events.write_text("\n".join(json.dumps(e) for e in [
        {"ts": "1", "type": "shown", "job_id": "", "payload": {}},
        {"ts": "2", "type": "saved", "job_id": "old", "payload": {}},
        {"ts": "3", "type": "saved", "job_id": "gone", "payload": {}},
        {"ts": "4", "type": "skipped", "job_id": "b",
         "payload": {"title": "Role B", "company": "Co", "tags": ["cold_sales"], "reason": "r"}}]), encoding="utf-8")
    site = tmp_path / "site_jobs.jsonl"
    site.write_text(json.dumps(Job(id="old", ats="x", board="b", external_id="1", company="Old Co",
                                   title="Old Role", url="u").to_dict()) + "\n", encoding="utf-8")
    got = {e.job_id: e for e in learn.read_examples(labels, events, site)}
    assert set(got) == {"a", "b", "old"}                                   # "gone" has no title anywhere
    assert (got["a"].kind, got["a"].tags) == ("no", {"engineering"})
    assert (got["b"].kind, got["b"].tags) == ("skipped", {"cold_sales"})   # the decision replaces the label
    assert (got["old"].kind, got["old"].title) == ("saved", "Old Role")
    assert learn.read_examples(tmp_path / "none.csv", tmp_path / "none.jsonl") == []


def test_preferences_carry_the_learning_and_purge_settings():
    prefs = config.preferences()
    assert set(prefs["learning"]) == set(learn.DEFAULTS)
    assert prefs["freshness"]["max_job_age_days"] > 0


# ---------------------------------------------------------------- purge of old jobs (S0)

PREFS = {"markets": {"europe": ["NL"]}, "freshness": {"max_job_age_days": 90}}


@pytest.mark.parametrize("posted, first_seen, dropped", [
    ("2026-08-13", "", True),                       # 91 days
    ("2026-08-14", "", False),                      # 90 days: kept
    ("", "2026-07-01T05:00:00Z", True),             # no posting date: first seen counts
    ("2026-11-01", "2026-01-01T00:00:00Z", False),  # the posting date wins over first seen
    ("", "", False),                                # unknown age never drops a job
    ("not a date", "", False),
])
def test_old_jobs_are_dropped_by_age(posted, first_seen, dropped):
    rules = S0Rules(PREFS, today=date(2026, 11, 12))
    j = rules.apply(job("Planner", posted_at=posted, first_seen=first_seen))
    assert j.s0_pass is not dropped
    assert j.s0_reason.startswith("stale: posted") is dropped


def test_age_rule_is_off_without_today_or_with_zero_days():
    old = dict(posted_at="2020-01-01")
    assert S0Rules(PREFS).apply(job("Planner", **old)).s0_pass
    assert S0Rules({**PREFS, "freshness": {"max_job_age_days": 0}}, today=date(2026, 11, 12)).apply(job("Planner", **old)).s0_pass


# ---------------------------------------------------------------- pipeline wiring

def _collect(tmp_path, jobs, monkeypatch, **kw):
    monkeypatch.setattr("jobcopilot.collect.feeds.FEEDS", {})
    monkeypatch.setattr("jobcopilot.collect.feeds.KEYED_FEEDS", {})
    boards = sorted({j.board for j in jobs})
    write_companies(tmp_path / "companies.csv", [Company(slug=f"greenhouse:{b}", name=b.title(), ats="greenhouse",
                                                         board=b, tier=1) for b in boards])

    def fetch(ats, board, client):
        return [Job.from_dict(j.to_dict()) for j in jobs if j.board == board]

    def embed(texts):
        return [[1.0, 0.0] for _ in texts]   # every job equally similar: only freshness and learning order them

    return pipeline.collect(tmp_path, now=NOW, fetch=fetch, sleep=lambda s: None, rates={"EUR": 1.0}, skills=None,
                            client=httpx.Client(), embed=embed, profile="# P\n\n## Proven\n\n- Planning work.\n", **kw)


def test_pipeline_ranks_by_feedback_purges_old_jobs_and_demotes_the_disliked_board(tmp_path, monkeypatch):
    place = dict(location_raw="Amsterdam, Netherlands", posted_at="2026-11-10")
    jobs = [job("Revenue Operations Analyst", "Likedco", **place), job("Office Planner", "Plainco", **place),
            job("Data Scientist", "Dataco", **place), job("Data Scientist II", "Dataco", **place),
            job("Office Planner", "Oldco", location_raw="Amsterdam, Netherlands", posted_at="2026-05-01")]
    lrn = Learned([ex("Revenue Operations", "apply"), ex("Senior Data Scientist", "no", ["not_my_field"])], {})
    rep = _collect(tmp_path, jobs, monkeypatch, learned=lrn, max_tier1=10)
    by = {(j.company, j.title): j for j in runner.load_jobs(tmp_path / "jobs_live.jsonl")}
    liked, plain, bad = by["Likedco", "Revenue Operations Analyst"], by["Plainco", "Office Planner"], by["Dataco", "Data Scientist"]
    assert liked.s1_score == pytest.approx(plain.s1_score + 0.10)
    assert bad.s1_score == pytest.approx(plain.s1_score - 0.30)
    stale = by["Oldco", "Office Planner"]
    assert not stale.s0_pass and stale.s0_reason.startswith("stale:") and stale.description == ""
    site = [j.title for j in runner.load_jobs(tmp_path / "site_jobs.jsonl")]
    assert site == ["Revenue Operations Analyst", "Office Planner", "Data Scientist", "Data Scientist II"]
    text = "\n".join(rep.lines())
    assert "learn:    2 labels and decisions: 1 liked roles, 1 disliked roles" in text
    assert "1 jobs ranked higher, 2 lower" in text and "stale 1" in text
    # Gathering follows the ranking: of the 3 scored boards only the best quarter (1) stays in tier 1,
    # so the board with only disliked roles is read weekly, not daily.
    tiers = {c.board: c.tier for c in read_companies(tmp_path / "companies.csv")}
    assert tiers == {"likedco": 1, "plainco": 2, "dataco": 2, "oldco": 2}


def test_pipeline_reads_the_site_files_by_default_and_never_goes_below_zero(tmp_path, monkeypatch):
    labels = tmp_path / "state" / "eval_labels.csv"
    monkeypatch.setenv("JOBCOPILOT_LABELS_PATH", str(labels))
    monkeypatch.setenv("JOBCOPILOT_EVENTS_PATH", str(tmp_path / "state" / "events.jsonl"))
    jobs = [job("Data Scientist", "Dataco", location_raw="Amsterdam, Netherlands", posted_at="2026-08-20")]
    for _ in range(4):   # four refusals for the role: the score cannot fall below zero
        store.append_label(labels, jobs[0], "no", "Not my field", ["not_my_field"])
    rep = _collect(tmp_path, jobs, monkeypatch)
    assert rep.learn.startswith("1 labels and decisions: 0 liked roles, 1 disliked roles")
    (only,) = runner.load_jobs(tmp_path / "jobs_live.jsonl")
    assert only.s0_pass and 0.0 <= only.s1_score < 0.6
