"""M3 enrichment: pure functions that add language, seniority, country, salary, requirements,
repost and skill signals to a Job. No AI, no soft requirement ever blocks a job."""

from __future__ import annotations

from jobcopilot.enrich.language import detect_language
from jobcopilot.enrich.location import location_to_country
from jobcopilot.enrich.requirements import coding_asked, required_languages, title_languages, years_asked
from jobcopilot.enrich.salary import parse_salary, parse_variable_salary
from jobcopilot.enrich.seniority import seniority_from_title
from jobcopilot.models import Job


def enrich_job(job: Job, *, rates: dict[str, float] | None = None, skills=None) -> Job:
    """Fill the M3 fields in place and return the job. `skills` is an esco.SkillMatcher or None.
    Reposts are set separately (reposts.repost_counts) because they need the whole job set."""
    text = f"{job.title}\n{job.description}"
    job.language = detect_language(job.description or job.title)
    job.seniority = seniority_from_title(job.title)
    if not job.country:
        job.country = location_to_country(job.location_raw)
    # A salary parsed from text is re-derived on every run, so a corrected rule reaches jobs kept from
    # earlier runs (a stale figure once kept a commission ceiling as a visa-OPEN salary). A salary the
    # source gave in its own fields (salary_source "posting") is data, not a parse, and is kept.
    if job.salary_source != "posting":
        job.salary_min = job.salary_max = job.salary_eur_year = None
        job.salary_currency = job.salary_period = job.salary_source = ""
        sal = parse_salary(job.description, rates, job.country)
        if sal:
            job.salary_min, job.salary_max = sal.min, sal.max
            job.salary_currency, job.salary_period, job.salary_eur_year = sal.currency, sal.period, sal.eur_year
            job.salary_source = "text"
    job.salary_variable_eur_year = job.salary_variable_raw = None
    var = parse_variable_salary(job.description, rates, job.country)
    if var:
        job.salary_variable_eur_year = var.eur_year
        job.salary_variable_raw = f"{var.min:g}-{var.max:g} {var.currency}/{var.period or '?'}"
    job.years_asked = years_asked(job.description)
    job.coding_asked = coding_asked(job.description)
    in_title = title_languages(job.title)          # stronger than what the text says about the same language
    named = {x.split(":")[0] for x in in_title}
    job.languages_required = sorted(in_title + [x for x in required_languages(job.description) if x.split(":")[0] not in named])
    if skills is not None:
        job.skills = [s.uri for s in skills.match(text)]
    return job
