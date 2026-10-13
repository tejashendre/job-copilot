"""Jobicy remote jobs. Terms: credit Jobicy with a direct link and send applications to the original job
URL: `Job.url` is the Jobicy-provided URL, `Job.board` is "jobicy". One request per call."""

from __future__ import annotations

import httpx

from jobcopilot.collect.common import BoardError, get_json, html_to_text, iso_date
from jobcopilot.collect.feeds.base import number, salary_period
from jobcopilot.models import DESCRIPTION_LIMIT, Ats, Job, job_id

SOURCE = "jobicy"
URL = "https://jobicy.com/api/v2/remote-jobs"


def fetch(client: httpx.Client | None = None, *, count: int = 100) -> list[Job]:
    data = get_json(URL, client=client, params={"count": count})
    items = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise BoardError("jobicy: unexpected payload shape")
    jobs = []
    for j in items:
        try:
            ext = str(j["id"])
            lo, hi = number(j.get("salaryMin")), number(j.get("salaryMax"))
            jobs.append(Job(
                id=job_id(Ats.FEED.value, SOURCE, ext), ats=Ats.FEED.value, board=SOURCE, external_id=ext,
                company=j.get("companyName") or "", title=j["jobTitle"].strip(), url=j["url"],
                location_raw=" ".join((j.get("jobGeo") or "").split()), remote="remote",
                department=", ".join(j.get("jobIndustry") or []), employment_type=", ".join(j.get("jobType") or []),
                posted_at=iso_date(j.get("pubDate")),
                salary_min=lo, salary_max=hi, salary_source="posting" if (lo or hi) else "",
                salary_currency=(j.get("salaryCurrency") or "") if (lo or hi) else "",
                salary_period=salary_period(j.get("salaryPeriod")) if (lo or hi) else "",
                description=html_to_text(j.get("jobDescription") or j.get("jobExcerpt") or "")[:DESCRIPTION_LIMIT],
            ))
        except (KeyError, TypeError, AttributeError) as exc:
            raise BoardError(f"jobicy: malformed job: {exc!r}") from exc
    return jobs
