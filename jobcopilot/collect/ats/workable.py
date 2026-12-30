from __future__ import annotations

import httpx

from jobcopilot.collect.common import BoardError, country_iso, get_json, html_to_text, iso_date
from jobcopilot.models import Ats, Job, job_id

URL = "https://apply.workable.com/api/v1/widget/accounts/{board}"


def fetch(board: str, client: httpx.Client | None = None) -> list[Job]:
    data = get_json(URL.format(board=board), client=client, params={"details": "true"})
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        raise BoardError("workable: unexpected payload shape")
    jobs = []
    for j in data["jobs"]:
        try:
            ext = str(j["shortcode"])
            parts = [j.get("city", ""), j.get("state", ""), j.get("country", "")]
            jobs.append(Job(
                id=job_id(Ats.WORKABLE.value, board, ext), ats=Ats.WORKABLE.value, board=board,
                external_id=ext, company=data.get("name") or board, title=j["title"].strip(),
                url=j.get("url") or j["shortlink"], location_raw=", ".join(p for p in parts if p),
                country=country_iso(j.get("country", "")), remote="remote" if j.get("telecommuting") else "",
                department=j.get("department", "") or "", employment_type=j.get("employment_type", "") or "",
                posted_at=iso_date(j.get("published_on")),
                description=html_to_text(j.get("description", "")),
            ))
        except (KeyError, TypeError, AttributeError) as exc:
            raise BoardError(f"workable: malformed job: {exc!r}") from exc
    return jobs
