from __future__ import annotations

import httpx

from jobcopilot.collect.common import BoardError, country_iso, get_json, html_to_text, iso_date, remote_kind
from jobcopilot.models import DESCRIPTION_LIMIT, Ats, Job, job_id

URL = "https://api.lever.co/v0/postings/{board}"


def fetch(board: str, client: httpx.Client | None = None) -> list[Job]:
    data = get_json(URL.format(board=board), client=client, params={"mode": "json"})
    if not isinstance(data, list):
        raise BoardError("lever: unexpected payload shape")
    jobs = []
    for j in data:
        try:
            ext = str(j["id"])
            cats = j.get("categories") or {}
            desc = "\n\n".join(x for x in (j.get("descriptionPlain", ""), j.get("additionalPlain", "")) if x)
            if not desc:
                desc = html_to_text(j.get("description", ""))
            jobs.append(Job(
                id=job_id(Ats.LEVER.value, board, ext), ats=Ats.LEVER.value, board=board,
                external_id=ext, company=board, title=j["text"].strip(), url=j["hostedUrl"],
                location_raw=cats.get("location", ""), country=country_iso(j.get("country", "")),
                remote=remote_kind(j.get("workplaceType", "")), department=cats.get("department", ""),
                employment_type=cats.get("commitment", ""), posted_at=iso_date(j.get("createdAt")),
                description=desc[:DESCRIPTION_LIMIT],
            ))
        except (KeyError, TypeError, AttributeError) as exc:
            raise BoardError(f"lever: malformed job: {exc!r}") from exc
    return jobs
