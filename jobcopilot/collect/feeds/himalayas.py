"""Himalayas remote jobs. Free public API, no key; links back to himalayas.app via `applicationLink`."""

from __future__ import annotations

import httpx

from jobcopilot.collect.common import BoardError, get_json, html_to_text, iso_date
from jobcopilot.collect.feeds.base import PAGE_PAUSE, epoch_to_ms, number, pause, salary_period
from jobcopilot.models import DESCRIPTION_LIMIT, Ats, Job, job_id

SOURCE = "himalayas"
URL = "https://himalayas.app/jobs/api"
PAGE_SIZE = 20  # the API caps `limit` at 20


def fetch(client: httpx.Client | None = None, *, max_pages: int = 3, pause_s: float = PAGE_PAUSE) -> list[Job]:
    jobs: list[Job] = []
    cursor = ""
    for page in range(max_pages):
        params = {"limit": PAGE_SIZE}
        if cursor:
            params["cursor"] = cursor
        data = get_json(URL, client=client, params=params)
        items = data.get("jobs") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise BoardError("himalayas: unexpected payload shape")
        for j in items:
            try:
                jobs.append(_job(j))
            except (KeyError, TypeError, AttributeError) as exc:
                raise BoardError(f"himalayas: malformed job: {exc!r}") from exc
        cursor = data.get("nextCursor") or ""
        if not cursor or not items:
            break
        if page + 1 < max_pages:
            pause(pause_s)
    return jobs


def _job(j: dict) -> Job:
    url = j["applicationLink"]
    ext = str(j.get("guid") or url)
    region = ", ".join(j.get("locationRestrictions") or [])
    lo, hi = number(j.get("minSalary")), number(j.get("maxSalary"))
    return Job(
        id=job_id(Ats.FEED.value, SOURCE, ext), ats=Ats.FEED.value, board=SOURCE, external_id=ext,
        company=j.get("companyName") or "", title=j["title"].strip(), url=url,
        location_raw=region, remote="remote",
        department=", ".join(j.get("parentCategories") or []), employment_type=j.get("employmentType") or "",
        posted_at=iso_date(epoch_to_ms(j.get("pubDate"))),
        salary_min=lo, salary_max=hi, salary_source="posting" if (lo or hi) else "",
        salary_currency=(j.get("currency") or "") if (lo or hi) else "",
        salary_period=salary_period(j.get("salaryPeriod")) if (lo or hi) else "",
        description=html_to_text(j.get("description") or j.get("excerpt") or "")[:DESCRIPTION_LIMIT],
    )
