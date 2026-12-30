"""Slice 4.3: enrichment cache by content hash, per-stage timings, refetch backlog budget."""

from __future__ import annotations

from datetime import date, timedelta

from jobcopilot import pipeline
from jobcopilot.collect import runner
from jobcopilot.enrich import cache as cache_mod
from jobcopilot.enrich import enrich_job
from jobcopilot.enrich.cache import KEEP_DAYS, EnrichCache, make_context
from jobcopilot.models import Job, job_id
from jobcopilot.registry.store import write_companies
from test_pipeline import _co, _collect, _job, feeds  # noqa: F401  (pytest puts tests/ on sys.path; "tests" can be shadowed by an installed package)

TEXT = "Great role in Berlin. 5+ years of experience required. Salary 60000 USD per year. German fluent."


def _j(ext="1", **kw):
    kw.setdefault("title", "Senior Data Engineer")
    kw.setdefault("description", TEXT)
    kw.setdefault("location_raw", "Berlin, Germany")
    return _job("greenhouse", "acme", ext, **kw)


def test_hit_gives_the_same_fields_as_a_fresh_enrichment(tmp_path):
    path = tmp_path / "enrich.json"
    ctx = make_context(None)
    first = EnrichCache(path, ctx)
    a = first.enrich(_j())
    first.save()
    second = EnrichCache(path, ctx)
    b = second.enrich(_j())
    ref = enrich_job(_j())
    assert (second.hits, second.misses) == (1, 0)
    for f in cache_mod.FIELDS:
        assert getattr(b, f) == getattr(a, f) == getattr(ref, f)


def test_changed_title_description_or_location_is_enriched_again(tmp_path):
    c = EnrichCache(tmp_path / "e.json", make_context(None))
    c.enrich(_j())
    c.enrich(_j(title="Junior Data Engineer"))
    c.enrich(_j(description=TEXT + " Extra."))
    c.enrich(_j(location_raw="Paris, France"))
    assert (c.hits, c.misses) == (0, 4)
    c.enrich(_j())
    assert c.hits == 1


def test_context_change_starts_an_empty_cache(tmp_path):
    path = tmp_path / "e.json"
    c = EnrichCache(path, make_context({"USD": 0.9}))
    c.enrich(_j())
    c.save()
    d = EnrichCache(path, make_context({"USD": 0.8}))  # new FX rates
    d.enrich(_j())
    assert (d.hits, d.misses) == (0, 1)


def test_posting_salary_is_kept_and_not_overwritten_by_a_cached_text_salary(tmp_path):
    c = EnrichCache(tmp_path / "e.json", make_context(None))
    c.enrich(_j("1"))  # text salary: 60000 USD
    j = _j("2")
    j.salary_source, j.salary_min, j.salary_max, j.salary_currency = "posting", 90000, 90000, "EUR"
    c.enrich(j)
    assert j.salary_source == "posting" and j.salary_min == 90000 and j.salary_currency == "EUR"


def test_unreadable_cache_file_is_ignored_and_gone_jobs_are_pruned(tmp_path):
    path = tmp_path / "e.json"
    path.write_text("{not json", encoding="utf-8")
    day = date(2026, 10, 1)
    c = EnrichCache(path, make_context(None), today=day)
    c.enrich(_j("1"))
    c.enrich(_j("2", title="Other"))
    c.save()
    # Slice 4.4: an entry not used in a run is kept for KEEP_DAYS, because an S0-dropped job is stored
    # minimal and is enriched again only when its board is read (tier 2: once a week).
    d = EnrichCache(path, make_context(None), today=day + timedelta(days=7))
    d.enrich(_j("1"))
    d.save()
    assert len(EnrichCache(path, make_context(None)).entries) == 2
    e = EnrichCache(path, make_context(None), today=day + timedelta(days=KEEP_DAYS + 1))
    e.enrich(_j("1"))
    e.save()
    assert len(EnrichCache(path, make_context(None)).entries) == 1


def test_second_run_on_the_same_data_re_enriches_only_changed_jobs(tmp_path, feeds):
    write_companies(tmp_path / "companies.csv", [_co("acme")])
    boards = lambda: {("greenhouse", "acme"): [_j("1"), _j("2", title="Data Engineer"), _j("3", title="Analyst")],
                      ("feed", "remotive"): [], ("feed", "jobicy"): []}
    cp = tmp_path / "enrich.json"
    r1 = _collect(tmp_path, boards(), enrich_cache=cp)
    assert r1.enrich_cached == 0
    r2 = _collect(tmp_path, boards(), enrich_cache=cp)
    assert r2.enriched == 3 and r2.enrich_cached == 3
    changed = boards()
    changed[("greenhouse", "acme")][0].description = TEXT + " Now with a new paragraph."
    r3 = _collect(tmp_path, changed, enrich_cache=cp)
    assert r3.enriched == 3 and r3.enrich_cached == 2


def test_report_shows_per_stage_timings(tmp_path, feeds):
    write_companies(tmp_path / "companies.csv", [_co("acme")])
    rep = _collect(tmp_path, {("greenhouse", "acme"): [_j()], ("feed", "remotive"): [], ("feed", "jobicy"): []})
    for stage in ("collect", "enrich", "s0", "refetch", "visa", "s1", "save"):
        assert stage in rep.stage_seconds
    line = next(x for x in rep.lines() if x.startswith("timings:"))
    assert "collect " in line and "enrich " in line
    assert any("from cache" in x for x in rep.lines())


def test_refetch_budget_drains_a_backlog_past_the_old_200_cap(tmp_path, feeds):
    write_companies(tmp_path / "companies.csv", [_co("sr", "smartrecruiters")])
    fresh = [_job("smartrecruiters", "sr", str(i), title="Partner Manager", location_raw="Berlin, Germany") for i in range(300)]
    rep = _collect(tmp_path, {("smartrecruiters", "sr"): fresh, ("feed", "remotive"): [], ("feed", "jobicy"): []},
                   refetch=lambda j, c: f"Full text {j.external_id}")
    assert pipeline.MAX_REFETCH > 200 and rep.descriptions_refetched == 300 and rep.descriptions_pending == 0


def test_refetch_time_budget_leaves_the_rest_pending(tmp_path, feeds, monkeypatch):
    write_companies(tmp_path / "companies.csv", [_co("sr", "smartrecruiters")])
    monkeypatch.setattr(pipeline, "REFETCH_SECONDS", 0)
    fresh = [_job("smartrecruiters", "sr", str(i), title="Partner Manager", location_raw="Berlin, Germany") for i in range(5)]
    rep = _collect(tmp_path, {("smartrecruiters", "sr"): fresh, ("feed", "remotive"): [], ("feed", "jobicy"): []},
                   refetch=lambda j, c: "text")
    assert rep.descriptions_refetched == 0 and rep.descriptions_pending == 5
