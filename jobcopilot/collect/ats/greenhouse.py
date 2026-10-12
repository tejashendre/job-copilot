from __future__ import annotations

import httpx

from jobcopilot.collect.common import BoardError, country_from_location, get_json, html_to_text, iso_date
from jobcopilot.models import Ats, Job, job_id

URL = "https://boards-api.greenhouse.io/v1/boards/{board}/jobs"


def fetch(board: str, client: httpx.Client | None = None) -> list[Job]:
    data = get_json(URL.format(board=board), client=client, params={"content": "true"})
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        raise BoardError("greenhouse: unexpected payload shape")
    jobs = []
    for j in data["jobs"]:
        try:
            ext = str(j["id"])
            location = (j.get("location") or {}).get("name", "")
            depts = j.get("departments") or []
            jobs.append(Job(
                id=job_id(Ats.GREENHOUSE.value, board, ext), ats=Ats.GREENHOUSE.value, board=board,
                external_id=ext, company=j.get("company_name") or board, title=j["title"].strip(),
                url=j["absolute_url"], location_raw=location, country=country_from_location(location),
                department=depts[0].get("name", "") if depts else "",
                posted_at=iso_date(j.get("first_published")),
                description=html_to_text(j.get("content", ""), unescape_first=True),
            ))
        except (KeyError, TypeError, AttributeError) as exc:
            raise BoardError(f"greenhouse: malformed job: {exc!r}") from exc
    return jobs
