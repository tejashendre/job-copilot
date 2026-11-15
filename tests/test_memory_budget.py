"""Slice 4.5: descriptions stored at 2,000 characters, one enrichment cache key for a job's fetch and its stored
copy, and a pipeline that streams the working file instead of loading it (600,000 jobs: tests/test_scale.py)."""

from __future__ import annotations

import json

import pytest

from jobcopilot.collect import publish, runner
from jobcopilot.collect.common import BoardError
from jobcopilot.enrich.cache import EnrichCache, make_context
from jobcopilot.models import STORED_DESCRIPTION_LIMIT, Job
from jobcopilot.registry.store import write_companies
from test_pipeline import _co, _collect, _job, feeds  # noqa: F401  (pytest puts tests/ on sys.path)

FILLER = "You will onboard marketplace partners and resolve their catalogue and billing cases. " * 40
# Both findings sit past the stored 2,000 characters: only the full fetch shows them.
LONG = FILLER[:2500] + " 5+ years of experience required. We do not offer visa sponsorship for this role."


def _long_job():
    return _job("greenhouse", "acme", "1", title="Partner Manager", location_raw="Amsterdam, Netherlands",
                description=LONG)


def _lines(path):
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def test_stored_text_is_cut_and_a_kept_job_keeps_what_its_full_text_showed(tmp_path, feeds):
    write_companies(tmp_path / "companies.csv", [_co("acme")])
    cp = tmp_path / "enrich.json"
    _collect(tmp_path, {("greenhouse", "acme"): [_long_job()], ("feed", "remotive"): [], ("feed", "jobicy"): []},
             enrich_cache=cp)
    first = runner.load_jobs(tmp_path / "jobs_live.jsonl")[0]
    assert len(first.description) == STORED_DESCRIPTION_LIMIT and first.years_asked == 5
    assert first.s0_pass and "not offer visa sponsorship" in first.visa_reason and first.visa != "OPEN"

    # The board fails: the job is kept with its cut text. Enrichment and visa phrases come from the cache entry
    # made on the full text, so nothing the full text showed is lost.
    rep = _collect(tmp_path, {("greenhouse", "acme"): BoardError("HTTP 500", retryable=False),
                              ("feed", "remotive"): [], ("feed", "jobicy"): []}, enrich_cache=cp)
    kept = runner.load_jobs(tmp_path / "jobs_live.jsonl")[0]
    assert (rep.enriched, rep.enrich_cached) == (1, 1)
    assert kept.years_asked == 5 and (kept.visa, kept.visa_reason) == (first.visa, first.visa_reason)

    # Read again: the fresh full text has the same key as the stored copy, so it is not enriched again.
    rep = _collect(tmp_path, {("greenhouse", "acme"): [_long_job()], ("feed", "remotive"): [], ("feed", "jobicy"): []},
                   enrich_cache=cp)
    assert (rep.enriched, rep.enrich_cached) == (1, 1)


def test_fetch_and_stored_copy_share_one_cache_key():
    full = _long_job()
    stored = Job.from_dict(runner.record(full))
    assert len(stored.description) < len(full.description) and EnrichCache.key(stored) == EnrichCache.key(full)
    changed = _long_job()
    changed.description = "New first line. " + LONG
    assert EnrichCache.key(changed) != EnrichCache.key(full)


def test_old_single_object_cache_file_starts_empty(tmp_path):
    ctx = make_context(None)
    path = tmp_path / "enrich.json"
    path.write_text(json.dumps({"context": ctx, "entries": {"abc": {"language": "en"}}}), encoding="utf-8")
    c = EnrichCache(path, ctx)
    assert c.entries == {}
    c.enrich(_long_job())
    c.save()
    assert len(EnrichCache(path, ctx).entries) == 1


def test_pipeline_streams_the_working_file(tmp_path, feeds, monkeypatch):
    write_companies(tmp_path / "companies.csv", [_co("acme"), _co("other")])
    kept = _job("greenhouse", "other", "k", title="Account Manager", location_raw="Berlin, Germany", description="Hi.")
    runner.save_jobs(tmp_path / "jobs_live.jsonl", [kept])

    def whole_file(*a, **kw):
        raise AssertionError("the whole working file was loaded or written at once")

    for name in ("load_jobs", "save_jobs"):
        monkeypatch.setattr(runner, name, whole_file)
    monkeypatch.setattr(publish, "write_site_jobs", whole_file)
    monkeypatch.setattr(publish, "site_jobs", whole_file)
    rep = _collect(tmp_path, {("greenhouse", "acme"): [_long_job()], ("greenhouse", "other"): BoardError("x"),
                              ("feed", "remotive"): [], ("feed", "jobicy"): []})
    assert rep.health.jobs_live == 2 and rep.s0_pass == 2 and rep.site_jobs == 2
    assert sorted(p.name for p in tmp_path.iterdir()) == ["companies.csv", "jobs_live.jsonl", "run_health.json",
                                                         "site_jobs.jsonl", "watchlist.json"]   # spill and work files are gone
    ids = [d["id"] for d in _lines(tmp_path / "jobs_live.jsonl")]
    assert ids == sorted(ids)


def test_report_shows_peak_memory(tmp_path, feeds):
    write_companies(tmp_path / "companies.csv", [_co("acme")])
    rep = _collect(tmp_path, {("greenhouse", "acme"): [_long_job()], ("feed", "remotive"): [], ("feed", "jobicy"): []})
    if rep.peak_memory_gb is None:
        pytest.skip("this platform does not report peak memory (/proc/self/status)")
    assert rep.peak_memory_gb > 0 and any(x.startswith("memory:   peak ") for x in rep.lines())


def test_working_file_out_of_id_order_is_refused(tmp_path):
    a, b = (_job("greenhouse", "acme", str(n)) for n in (1, 2))
    write_companies(tmp_path / "companies.csv", [])
    lo, hi = sorted([a, b], key=lambda j: j.id)
    (tmp_path / "jobs_live.jsonl").write_text(runner.dumps(hi) + runner.dumps(lo), encoding="utf-8")
    with pytest.raises(ValueError, match="not sorted by id"):
        runner.run(tmp_path, fetch=lambda *a: [], sleep=lambda s: None, demote_after_days=60)
