"""RemoteOK remote jobs. Terms: link back (follow) to the RemoteOK URL and name Remote OK as the source;
no use of their logo. `Job.url` is the RemoteOK page, `Job.board` is "remoteok". One request per call."""

from __future__ import annotations

import httpx

from jobcopilot.collect.common import BoardError, get_json, html_to_text, iso_date
from jobcopilot.collect.feeds.base import number
from jobcopilot.models import DESCRIPTION_LIMIT, Ats, Job, job_id

SOURCE = "remoteok"
URL = "https://remoteok.com/api"


def fetch(client: httpx.Client | None = None) -> list[Job]:
    data = get_json(URL, client=client)
    if not isinstance(data, list):
        raise BoardError("remoteok: unexpected payload shape")
    jobs = []
    for j in data:
        if not isinstance(j, dict) or "id" not in j:
            continue  # element 0 is the legal notice, not a job
        try:
            ext = str(j["id"])
            lo, hi = number(j.get("salary_min")), number(j.get("salary_max"))
            jobs.append(Job(
                id=job_id(Ats.FEED.value, SOURCE, ext), ats=Ats.FEED.value, board=SOURCE, external_id=ext,
                company=j.get("company") or "", title=j["position"].strip(), url=j["url"],
                location_raw=j.get("location") or "", remote="remote",
                employment_type="", department=", ".join(j.get("tags") or []),
                posted_at=iso_date(j.get("date")),
                salary_min=lo, salary_max=hi, salary_source="posting" if (lo or hi) else "",
                salary_currency="USD" if (lo or hi) else "", salary_period="year" if (lo or hi) else "",
                description=html_to_text(j.get("description") or "")[:DESCRIPTION_LIMIT],
            ))
        except (KeyError, TypeError, AttributeError) as exc:
            raise BoardError(f"remoteok: malformed job: {exc!r}") from exc
    return jobs
