"""Sweden JobTech (Arbetsformedlingen) job search. Open API, no key. Source: jobsearch.api.jobtechdev.se."""

from __future__ import annotations

import httpx

from jobcopilot.collect.common import BoardError, get_json, html_to_text, iso_date
from jobcopilot.collect.feeds.base import PAGE_PAUSE, pause
from jobcopilot.models import DESCRIPTION_LIMIT, Ats, Job, job_id

SOURCE = "jobtech_se"
URL = "https://jobsearch.api.jobtechdev.se/search"
PAGE_SIZE = 100


def fetch(client: httpx.Client | None = None, *, max_pages: int = 3, pause_s: float = PAGE_PAUSE) -> list[Job]:
    jobs: list[Job] = []
    for page in range(max_pages):
        data = get_json(URL, client=client, params={"limit": PAGE_SIZE, "offset": page * PAGE_SIZE})
        hits = data.get("hits") if isinstance(data, dict) else None
        if not isinstance(hits, list):
            raise BoardError("jobtech_se: unexpected payload shape")
        for h in hits:
            if h.get("removed"):
                continue
            try:
                jobs.append(_job(h))
            except (KeyError, TypeError, AttributeError) as exc:
                raise BoardError(f"jobtech_se: malformed job: {exc!r}") from exc
        if len(hits) < PAGE_SIZE:
            break
        if page + 1 < max_pages:
            pause(pause_s)
    return jobs


def _job(h: dict) -> Job:
    ext = str(h["id"])
    addr = h.get("workplace_address") or {}
    employer = h.get("employer") or {}
    desc = (h.get("description") or {}).get("text") or ""
    place = addr.get("city") or addr.get("municipality") or ""
    return Job(
        id=job_id(Ats.FEED.value, SOURCE, ext), ats=Ats.FEED.value, board=SOURCE, external_id=ext,
        company=employer.get("name") or "", title=(h.get("headline") or "").strip(),
        url=h["webpage_url"], location_raw=place, country="SE",
        department=((h.get("occupation_field") or {}).get("label")) or "",
        employment_type=((h.get("working_hours_type") or {}).get("label")) or "",
        posted_at=iso_date(h.get("publication_date")),
        description=html_to_text(desc)[:DESCRIPTION_LIMIT],
    )
