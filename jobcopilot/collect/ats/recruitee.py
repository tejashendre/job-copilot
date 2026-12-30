from __future__ import annotations

import httpx

from jobcopilot.collect.common import BoardError, country_iso, get_json, html_to_text, iso_date
from jobcopilot.models import DESCRIPTION_LIMIT, Ats, Job, job_id

URL = "https://{board}.recruitee.com/api/offers/"


def fetch(board: str, client: httpx.Client | None = None) -> list[Job]:
    data = get_json(URL.format(board=board), client=client)
    if not isinstance(data, dict) or not isinstance(data.get("offers"), list):
        raise BoardError("recruitee: unexpected payload shape")
    jobs = []
    for j in data["offers"]:
        try:
            if j.get("status", "published") != "published":
                continue
            ext = str(j["id"])
            kind = "remote" if j.get("remote") else "hybrid" if j.get("hybrid") else "onsite" if j.get("on_site") else ""
            desc = "\n\n".join(x for x in (html_to_text(j.get("description", "")), html_to_text(j.get("requirements", ""))) if x)
            jobs.append(Job(
                id=job_id(Ats.RECRUITEE.value, board, ext), ats=Ats.RECRUITEE.value, board=board,
                external_id=ext, company=j.get("company_name") or board, title=j["title"].strip(),
                url=j["careers_url"], location_raw=j.get("location", ""),
                country=country_iso(j.get("country_code", "")), remote=kind,
                department=j.get("department") or "", employment_type=j.get("employment_type_code") or "",
                posted_at=iso_date(j.get("published_at")), description=desc[:DESCRIPTION_LIMIT],
            ))
        except (KeyError, TypeError, AttributeError) as exc:
            raise BoardError(f"recruitee: malformed job: {exc!r}") from exc
    return jobs
