"""SmartRecruiters. The list endpoint carries no posting text: `description` stays empty and
the text is refetched on demand from `GET .../postings/{id}` (one request per job)."""

from __future__ import annotations

import httpx

from jobcopilot.collect.common import BoardError, country_iso, get_json, iso_date
from jobcopilot.models import Ats, Job, job_id

URL = "https://api.smartrecruiters.com/v1/companies/{board}/postings"
PAGE = 100
MAX_PAGES = 100


def fetch(board: str, client: httpx.Client | None = None) -> list[Job]:
    jobs: list[Job] = []
    offset = 0
    for _ in range(MAX_PAGES):
        data = get_json(URL.format(board=board), client=client, params={"limit": PAGE, "offset": offset})
        if not isinstance(data, dict) or not isinstance(data.get("content"), list):
            raise BoardError("smartrecruiters: unexpected payload shape")
        for j in data["content"]:
            try:
                ext = str(j["id"])
                loc = j.get("location") or {}
                kind = "remote" if loc.get("remote") else "hybrid" if loc.get("hybrid") else ""
                jobs.append(Job(
                    id=job_id(Ats.SMARTRECRUITERS.value, board, ext), ats=Ats.SMARTRECRUITERS.value,
                    board=board, external_id=ext, company=(j.get("company") or {}).get("name") or board,
                    title=j["name"].strip(), url=f"https://jobs.smartrecruiters.com/{(j.get('company') or {}).get('identifier', board)}/{ext}",
                    location_raw=loc.get("fullLocation", ""), country=country_iso(loc.get("country", "")),
                    remote=kind, department=(j.get("department") or {}).get("label", ""),
                    employment_type=(j.get("typeOfEmployment") or {}).get("label", ""),
                    posted_at=iso_date(j.get("releasedDate")),
                ))
            except (KeyError, TypeError, AttributeError) as exc:
                raise BoardError(f"smartrecruiters: malformed job: {exc!r}") from exc
        offset += len(data["content"])
        if not data["content"] or offset >= int(data.get("totalFound", 0)):
            return jobs
    raise BoardError("smartrecruiters: too many pages")
