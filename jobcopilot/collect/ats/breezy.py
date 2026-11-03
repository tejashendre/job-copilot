"""Breezy HR boards: GET https://{board}.breezy.hr/json (public JSON). The list carries no posting text and
Breezy has no public text endpoint, so these jobs are ranked on title, location and department only."""

from __future__ import annotations

import httpx

from jobcopilot.collect.common import BoardError, country_iso, get_json, iso_date
from jobcopilot.models import Ats, Job, job_id

URL = "https://{board}.breezy.hr/json"


def fetch(board: str, client: httpx.Client | None = None) -> list[Job]:
    data = get_json(URL.format(board=board), client=client)
    if not isinstance(data, list):
        raise BoardError("breezy: unexpected payload shape")
    jobs = []
    for j in data:
        try:
            ext = str(j["id"])
            loc = j.get("location") or {}
            country = country_iso(((loc.get("country") or {}).get("id")) or "")
            dept = j.get("department")
            jobs.append(Job(
                id=job_id(Ats.BREEZY.value, board, ext), ats=Ats.BREEZY.value, board=board, external_id=ext,
                company=(j.get("company") or {}).get("name") or board, title=j["name"].strip(), url=j["url"],
                location_raw=loc.get("name") or "", country=country,
                remote="remote" if loc.get("is_remote") else "",
                department=dept if isinstance(dept, str) else "", employment_type=(j.get("type") or {}).get("name") or "",
                posted_at=iso_date(j.get("published_date")), description="",
            ))
        except (KeyError, TypeError, AttributeError) as exc:
            raise BoardError(f"breezy: malformed job: {exc!r}") from exc
    return jobs
