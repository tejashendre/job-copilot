"""The published slim file (slice 4.2): data/site_jobs.jsonl and the workflow that publishes it."""

from __future__ import annotations

import json
from pathlib import Path

from jobcopilot.collect import publish
from jobcopilot.models import DESCRIPTION_LIMIT, Job
from jobcopilot.site import store

ROOT = Path(__file__).resolve().parents[1]


def _job(i: int, **kw) -> Job:
    kw.setdefault("s0_pass", True)
    kw.setdefault("visa", "CHECK")
    kw.setdefault("title", f"Role {i}")
    return Job(id=f"{i:016x}", ats="greenhouse", board="acme", external_id=str(i), company="Acme",
               url=f"https://example.test/{i}", **kw)


def test_filter_order_trim_and_cap():
    jobs = [_job(1, visa="CHECK", s1_score=0.9), _job(2, visa="OPEN", s1_score=0.2),
            _job(3, visa="OPEN", s1_score=0.8, description="x" * 5000), _job(4, visa="CLOSED", s1_score=1.0),
            _job(5, visa="OPEN", s1_score=1.0, status="closed"), _job(6, visa="OPEN", s1_score=1.0, s0_pass=False),
            _job(7, visa="", s1_score=0.99)]
    out = publish.site_jobs(jobs, max_jobs=10)
    assert [j.external_id for j in out] == ["3", "2", "1", "7"]   # OPEN, then CHECK, then no verdict; S1 within
    assert len(out[0].description) == publish.SITE_DESCRIPTION_LIMIT
    assert len(jobs[2].description) == 5000                          # the working copy keeps its text
    assert [j.external_id for j in publish.site_jobs(jobs, max_jobs=2)] == ["3", "2"]


def test_site_file_for_100000_synthetic_jobs_stays_under_20_mb(tmp_path):
    text = ("Responsibilities include partner onboarding, stakeholder updates and process design. " * 80)[:DESCRIPTION_LIMIT]
    skills = [f"http://data.europa.eu/esco/skill/{n:08x}-0000-0000-0000-000000000000" for n in range(25)]
    jobs = [_job(i, visa=("OPEN", "CHECK", "CLOSED")[i % 3], s1_score=(i * 7919 % 1000) / 1000,
                 description=text, skills=skills, location_raw="Amsterdam, North Holland, Netherlands",
                 country="NL", visa_reason="NL highly skilled migrant: salary meets the threshold (route verified)")
            for i in range(100_000)]
    count = publish.write_site_jobs(tmp_path, jobs, max_jobs=3000)
    size = (tmp_path / publish.SITE_FILE).stat().st_size
    assert count == 3000
    assert size < 20 * 1024 * 1024, f"{size / 1e6:.1f} MB"
    lines = (tmp_path / publish.SITE_FILE).read_text(encoding="utf-8").split("\n")
    first = Job.from_dict(json.loads(lines[0]))
    assert first.visa == "OPEN" and first.s1_score == 0.999 and len(first.description) == 1500


def test_max_jobs_comes_from_preferences():
    assert publish.max_jobs_from_config() == 3000


def test_site_prefers_the_published_file(tmp_path):
    (tmp_path / "jobs_live.jsonl").write_text(json.dumps(_job(1).to_dict()) + "\n", encoding="utf-8")
    assert [j.external_id for j in store.load_jobs(tmp_path)] == ["1"]   # a local full run still works
    publish.write_site_jobs(tmp_path, [_job(2)], max_jobs=10)
    assert [j.external_id for j in store.load_jobs(tmp_path)] == ["2"]


def test_workflow_keeps_the_working_file_in_the_cache_and_force_pushes_one_orphan_commit():
    text = (ROOT / ".github" / "workflows" / "collect.yml").read_text(encoding="utf-8")
    assert ".cache/jobs_live.jsonl.gz" in text and "collect-jobs-" in text
    assert "actions/cache/restore@" in text and "actions/cache/save@" in text
    assert "--orphan" in text and "push --force" in text
    publish_step = text[text.index("name: Publish"):]
    assert "jobs_live" not in publish_step                       # the full working file never goes to git
    assert "site_jobs.jsonl" in publish_step and "companies.csv" in publish_step


def test_fit_list_and_europe_reserve_add_jobs_the_global_list_left_out():
    us = [_job(i, visa="OPEN", s1_score=0.9, country="US", fit_score=f) for i, f in zip(range(1, 6), (0, 0, 0, 0.8, 0.1))]
    eu = [_job(i, visa="CHECK", s1_score=0.1, country="DE", fit_score=f)
          for i, f in zip(range(6, 11), (0.2, 0.9, 0.05, 0.6, 0.3))]
    site = publish.SiteSet(3, max_jobs_europe=2, in_europe=lambda j: j.country == "DE", max_jobs_fit=1, min_fit=0.15)
    for j in us + eu:
        site.add(j)
    out = site.jobs()
    ids = {j.external_id for j in out}
    assert {"7", "9"} <= ids                       # Europe reserve: best fit, not best S1
    assert {"1", "2", "3"} <= ids                  # the global three by visa then S1
    assert len(ids) == len(out) == 5               # the fit list's one job (7) is already there: no job twice
    assert site.europe_seen == 5
    assert "8" not in ids and "5" not in ids       # under the minimum: in no extra list

    fit_only = publish.SiteSet(1, max_jobs_fit=2, min_fit=0.15)
    for j in us + eu:
        fit_only.add(j)
    assert {j.external_id for j in fit_only.jobs()} >= {"7", "4"}   # best fit in any market, US included


def test_extra_lists_are_off_without_a_size_and_set_in_preferences():
    jobs = [_job(1, visa="OPEN", s1_score=0.9, country="US"), _job(2, visa="CHECK", s1_score=0.1, country="DE", fit_score=0.9)]
    assert [j.external_id for j in publish.site_jobs(jobs, max_jobs=1)] == ["1"]
    kw = publish.reserves_from_config()
    assert kw["max_jobs_europe"] == 3000 and kw["max_jobs_fit"] == 3000
    member = kw["in_europe"]
    assert member(_job(3, country="FR")) and not member(_job(4, country="US"))
    assert member(_job(6, country="", location_raw="Remote - EMEA", remote="remote"))
    assert not member(_job(7, country="", location_raw="Remote - Latin America", remote="remote"))


def test_fit_scorer_gives_zero_to_titles_the_shortlist_skips():
    from jobcopilot.shortlist.build import fit_scorer
    fit = fit_scorer()
    duties = "Customer discovery with stakeholders, AI prototypes, API integration, adoption and ROI."
    assert fit("Implementation Consultant", duties) >= fit.watch > fit.minimum
    assert fit("Business Development Representative", duties) == 0.0
    assert fit("HR Operations Manager", duties) == 0.0


def test_family_reserve_publishes_each_family_best_by_s1_whatever_the_fit():
    """Slice F.2: fit_score measures only the AI desired work, so a research role has fit 0 and never reached
    the fit list or a market reserve. The family reserve takes the best of each family by visa then S1."""
    glob = [_job(i, visa="OPEN", s1_score=0.9) for i in range(1, 3)]
    f8 = [_job(i, s1_score=s, fit_score=0.0) for i, s in zip(range(3, 7), (0.1, 0.4, 0.3, 0.2))]
    rev = _job(7, s1_score=0.05)
    closed = _job(8, visa="CLOSED", s1_score=0.99)
    site = publish.SiteSet(2, max_jobs_family=2, min_fit=0.15)
    for j in glob:
        site.add(j)
    for j in f8:
        site.add(j, "F8")
    site.add(rev, "REVIEW")
    site.add(closed, "F8")                            # eligibility still decides: CLOSED is never published
    ids = {j.external_id for j in site.jobs()}
    assert ids == {"1", "2", "4", "5", "7"}           # global two, F8's best two by S1, the REVIEW job
    off = publish.SiteSet(2, min_fit=0.15)
    for j in f8:
        off.add(j, "F8")
    assert {j.external_id for j in off.jobs()} == {"4", "5"}   # no reserve: only the global list
    assert publish.reserves_from_config()["max_jobs_family"] == 300


def _site(n: int) -> publish.SiteSet:
    site = publish.SiteSet(10_000)
    for i in range(n):
        site.add(_job(i))
    return site


def test_a_sudden_shrink_is_held_back_once_then_published(tmp_path):
    path, rejected = tmp_path / publish.SITE_FILE, tmp_path / publish.REJECTED_FILE
    assert _site(400).write(tmp_path) == 400 and not rejected.exists()
    small = _site(150)
    assert small.write(tmp_path) == 150
    assert "150 jobs against 400 published" in small.held_back
    assert publish._lines(path) == 400 and publish._lines(rejected) == 150   # the site keeps the previous jobs
    again = _site(140)
    again.write(tmp_path)                                                   # a second small run in a row: published
    assert again.held_back == "" and publish._lines(path) == 140 and not rejected.exists()


def test_a_normal_run_clears_an_old_held_back_file_and_small_sites_are_not_guarded(tmp_path):
    _site(400).write(tmp_path)
    _site(100).write(tmp_path)
    assert (tmp_path / publish.REJECTED_FILE).exists()
    ok = _site(390)
    ok.write(tmp_path)
    assert ok.held_back == "" and not (tmp_path / publish.REJECTED_FILE).exists()
    tiny = tmp_path / "tiny"
    tiny.mkdir()
    _site(150).write(tiny)
    assert _site(10).write(tiny) == 10 and publish._lines(tiny / publish.SITE_FILE) == 10   # under 200: off


def test_a_market_kept_apart_has_its_own_places_and_takes_none_of_the_others():
    us = [_job(i, visa="CHECK", s1_score=0.9, country="US", fit_score=0.9) for i in range(1, 6)] + [_job(6, visa="OPEN", country="US", fit_score=0.2)]
    de = [_job(i, visa="CHECK", s1_score=0.1, country="DE", fit_score=0.3) for i in range(7, 10)]
    site = publish.SiteSet(3, max_jobs_fit=2, min_fit=0.15, max_jobs_separate=2, in_separate=lambda j: j.country == "US")
    for j in us + de:
        site.add(j, "F1")
    out = [j.external_id for j in site.jobs()]
    assert {"7", "8", "9"} <= set(out) and len(out) == 5
    assert "6" in out                                 # an open route first, whatever its fit


def test_target_families_have_a_larger_reserve_by_fit_with_senior_titles_last():
    jobs = [_job(1, fit_score=0.9, seniority="senior"), _job(2, fit_score=0.2), _job(3, fit_score=0.5), _job(4, fit_score=0.4)]
    site = publish.SiteSet(1, max_jobs_family=1, max_jobs_target=2, target_families=("F1",))
    site.add(_job(9, visa="OPEN", s1_score=1.0))
    for j in jobs:
        site.add(j, "F1")
    assert {j.external_id for j in site.jobs()} == {"9", "3", "4"}
    kw = publish.reserves_from_config()
    assert kw["target_families"] == ("F1", "F2") and kw["max_jobs_target"] == 1500 and kw["max_jobs_india"] == 2000
    assert kw["in_separate"](_job(5, country="US")) and not kw["in_separate"](_job(5, country="IN"))
