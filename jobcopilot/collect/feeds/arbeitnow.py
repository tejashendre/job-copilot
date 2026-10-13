"""Arbeitnow job board API (Germany and Europe, visa-sponsorship and relocation tags). Free, no key.
Terms: link back to arbeitnow.com (`Job.url` is the Arbeitnow page, `Job.board` is "arbeitnow")."""

from __future__ import annotations

import httpx

from jobcopilot.collect.common import BoardError, country_from_location, get_json, html_to_text, iso_date
from jobcopilot.collect.feeds.base import PAGE_PAUSE, epoch_to_ms, pause
from jobcopilot.models import DESCRIPTION_LIMIT, Ats, Job, job_id

SOURCE = "arbeitnow"
URL = "https://www.arbeitnow.com/api/job-board-api"


def fetch(client: httpx.Client | None = None, *, max_pages: int = 2, pause_s: float = PAGE_PAUSE) -> list[Job]:
    jobs: list[Job] = []
    for page in range(1, max_pages + 1):
        data = get_json(URL, client=client, params={"page": page})
        items = data.get("data") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise BoardError("arbeitnow: unexpected payload shape")
        for j in items:
            try:
                ext = str(j["slug"])
                loc = j.get("location") or ""
                jobs.append(Job(
                    id=job_id(Ats.FEED.value, SOURCE, ext), ats=Ats.FEED.value, board=SOURCE, external_id=ext,
                    company=j.get("company_name") or "", title=j["title"].strip(), url=j["url"],
                    location_raw=loc, country=country_from_location(loc),
                    remote="remote" if j.get("remote") else "",
                    department=", ".join(j.get("tags") or []), employment_type=", ".join(j.get("job_types") or []),
                    posted_at=iso_date(epoch_to_ms(j.get("created_at"))),
                    description=html_to_text(j.get("description") or "", unescape_first=True)[:DESCRIPTION_LIMIT],
                ))
            except (KeyError, TypeError, AttributeError) as exc:
                raise BoardError(f"arbeitnow: malformed job: {exc!r}") from exc
        if not items or not (data.get("links") or {}).get("next"):
            break
        if page < max_pages:
            pause(pause_s)
    return jobs
