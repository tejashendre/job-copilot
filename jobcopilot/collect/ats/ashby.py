from __future__ import annotations

import httpx

from jobcopilot.collect.common import BoardError, country_iso, get_json, html_to_text, iso_date, remote_kind
from jobcopilot.models import DESCRIPTION_LIMIT, Ats, Job, job_id

URL = "https://api.ashbyhq.com/posting-api/job-board/{board}"


def fetch(board: str, client: httpx.Client | None = None) -> list[Job]:
    data = get_json(URL.format(board=board), client=client, params={"includeCompensation": "true"})
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        raise BoardError("ashby: unexpected payload shape")
    jobs = []
    for j in data["jobs"]:
        try:
            if j.get("isListed") is False:
                continue
            ext = str(j["id"])
            addr = ((j.get("address") or {}).get("postalAddress")) or {}
            kind = remote_kind(j.get("workplaceType", ""))
            if not kind and j.get("isRemote"):
                kind = "remote"
            desc = j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml", ""))
            jobs.append(Job(
                id=job_id(Ats.ASHBY.value, board, ext), ats=Ats.ASHBY.value, board=board,
                external_id=ext, company=board, title=j["title"].strip(), url=j["jobUrl"],
                location_raw=j.get("location", ""), country=country_iso(addr.get("addressCountry", "")),
                remote=kind, department=j.get("department", ""),
                employment_type=j.get("employmentType", ""), posted_at=iso_date(j.get("publishedAt")),
                description=desc[:DESCRIPTION_LIMIT],
            ))
        except (KeyError, TypeError, AttributeError) as exc:
            raise BoardError(f"ashby: malformed job: {exc!r}") from exc
    return jobs
