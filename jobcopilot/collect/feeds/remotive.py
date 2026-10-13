"""Remotive remote jobs. Terms: link back to the Remotive URL and name Remotive as the source (both kept:
`Job.url` is the Remotive page, `Job.board` is "remotive"). Jobs are delayed 24 hours and the API asks for
at most 4 requests a day, so this makes exactly one request per call. Never republish these jobs."""

from __future__ import annotations

import httpx

from jobcopilot.collect.common import BoardError, get_json, html_to_text, iso_date
from jobcopilot.models import DESCRIPTION_LIMIT, Ats, Job, job_id

SOURCE = "remotive"
URL = "https://remotive.com/api/remote-jobs"


def fetch(client: httpx.Client | None = None) -> list[Job]:
    data = get_json(URL, client=client)
    items = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise BoardError("remotive: unexpected payload shape")
    jobs = []
    for j in items:
        try:
            ext = str(j["id"])
            jobs.append(Job(
                id=job_id(Ats.FEED.value, SOURCE, ext), ats=Ats.FEED.value, board=SOURCE, external_id=ext,
                company=j.get("company_name") or "", title=j["title"].strip(), url=j["url"],
                location_raw=j.get("candidate_required_location") or "", remote="remote",
                department=j.get("category") or "", employment_type=j.get("job_type") or "",
                posted_at=iso_date(j.get("publication_date")),
                description=html_to_text(j.get("description") or "")[:DESCRIPTION_LIMIT],
            ))
        except (KeyError, TypeError, AttributeError) as exc:
            raise BoardError(f"remotive: malformed job: {exc!r}") from exc
    return jobs
