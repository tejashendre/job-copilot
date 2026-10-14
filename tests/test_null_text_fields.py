"""Sources send explicit JSON nulls; a None text field must never reach the pipeline."""

from jobcopilot.enrich import enrich_job
from jobcopilot.enrich.cache import EnrichCache, make_context
from jobcopilot.models import Job


def _null_job() -> Job:
    return Job(id="n1", ats="recruitee", board="x", external_id="1", company="X", title="Analyst",
               url="https://x.recruitee.com/o/1", location_raw=None, description=None, department=None)


def test_none_text_fields_become_empty_strings():
    job = _null_job()
    assert job.location_raw == "" and job.description == "" and job.department == ""
    assert job.salary_min is None   # numbers stay None: only text fields are normalised


def test_enrichment_and_cache_survive_a_job_from_explicit_nulls(tmp_path):
    job = _null_job()
    enrich_job(job)
    cache = EnrichCache(tmp_path / "enrich.json", make_context(rates={"EUR": 1.0}))
    cache.enrich(_null_job(), rates={"EUR": 1.0})
