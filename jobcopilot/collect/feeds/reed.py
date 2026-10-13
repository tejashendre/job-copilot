"""Reed UK search API. Auth: HTTP Basic with the API key as username and an empty password.
The search endpoint returns a description snippet; `Job.url` is Reed's own job URL (attribution)."""

from __future__ import annotations

import httpx

from jobcopilot.collect.common import BoardError, html_to_text, iso_date
from jobcopilot.collect.feeds.base import PAGE_PAUSE, number, pause
from jobcopilot.collect.feeds.keyed import json_body, request, require
from jobcopilot.models import DESCRIPTION_LIMIT, Ats, Job, job_id

SOURCE = "reed"
URL = "https://www.reed.co.uk/api/1.0/search"
PAGE_SIZE = 100
ENV = ["REED_API_KEY"]


def _date(value: str) -> str:
    """Reed dates are dd/mm/yyyy."""
    parts = (value or "").split("/")
    if len(parts) == 3 and all(p.isdigit() for p in parts):
        return f"{parts[2]}-{parts[1].zfill(2)}-{parts[0].zfill(2)}"
    return iso_date(value)


def fetch(client: httpx.Client | None = None, *, env=None, max_pages: int = 3, pause_s: float = PAGE_PAUSE) -> list[Job]:
    key = require(SOURCE, ENV, env)["REED_API_KEY"]
    jobs: list[Job] = []
    for page in range(max_pages):
        resp = request("GET", URL, client=client, auth=(key, ""),
                       params={"resultsToTake": PAGE_SIZE, "resultsToSkip": page * PAGE_SIZE})
        data = json_body(resp, SOURCE)
        items = data.get("results") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise BoardError("reed: unexpected payload shape")
        for j in items:
            try:
                ext = str(j["jobId"])
                lo, hi = number(j.get("minimumSalary")), number(j.get("maximumSalary"))
                jobs.append(Job(
                    id=job_id(Ats.FEED.value, SOURCE, ext), ats=Ats.FEED.value, board=SOURCE, external_id=ext,
                    company=j.get("employerName") or "", title=j["jobTitle"].strip(), url=j["jobUrl"],
                    location_raw=j.get("locationName") or "", country="GB",
                    posted_at=_date(j.get("date")),
                    salary_min=lo, salary_max=hi, salary_source="posting" if (lo or hi) else "",
                    salary_currency=(j.get("currency") or "GBP") if (lo or hi) else "",
                    # Reed quotes annual figures unless a job is a day or hourly rate; it does not say, so
                    # the period stays empty rather than guessed.
                    description=html_to_text(j.get("jobDescription") or "")[:DESCRIPTION_LIMIT],
                ))
            except (KeyError, TypeError, AttributeError) as exc:
                raise BoardError(f"reed: malformed job: {exc!r}") from exc
        if len(items) < PAGE_SIZE:
            break
        if page + 1 < max_pages:
            pause(pause_s)
    return jobs
