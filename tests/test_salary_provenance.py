"""Salaries parsed from text are re-derived each run; salaries from a source's own fields are kept."""

from jobcopilot.enrich import enrich_job
from jobcopilot.models import Job

CYRUS = ("Als ausgebildeter Senior sind über unser Provisionsmodell bis zu 100.000 € pro Jahr realistisch. "
         "Wir suchen eine Person für Media Buying im Team in München mit Erfahrung im Performance Marketing.")


def _stale_job() -> Job:
    # as stored by an earlier run, when the old rule read the commission ceiling as a salary
    return Job(id="c1", ats="feed", board="arbeitnow", external_id="1", company="Cyrus Digital GmbH",
               title="Media Buyer (m/w/d)", url="https://www.arbeitnow.com/x", location_raw="Munich",
               description=CYRUS, salary_min=100000.0, salary_max=100000.0, salary_currency="EUR",
               salary_period="year", salary_eur_year=100000.0)


def test_stale_parsed_salary_is_cleared_when_the_rule_no_longer_finds_it():
    job = enrich_job(_stale_job(), rates={"EUR": 1.0})
    assert job.salary_eur_year is None and job.salary_min is None and job.salary_source == ""
    assert job.salary_variable_eur_year == 100000.0


def test_salary_from_the_sources_own_fields_is_kept():
    job = Job(id="r1", ats="feed", board="reed", external_id="1", company="X", title="Analyst",
              url="https://www.reed.co.uk/jobs/1", description="Join our analytics team in London.",
              salary_min=45000.0, salary_max=55000.0, salary_currency="GBP", salary_period="year",
              salary_source="posting")
    enrich_job(job, rates={"EUR": 1.0, "GBP": 0.85})
    assert (job.salary_min, job.salary_max, job.salary_source) == (45000.0, 55000.0, "posting")
