"""Pinpoint boards: GET https://{board}.pinpointhq.com/postings.json (public JSON with full posting text).
Locations carry a city but no country; enrichment maps cities to countries later."""

from __future__ import annotations

import httpx

from jobcopilot.collect.common import (
    BoardError,
    country_from_location,
    get_json,
    html_to_text,
    remote_kind,
)
from jobcopilot.models import DESCRIPTION_LIMIT, Ats, Job, job_id

URL = "https://{board}.pinpointhq.com/postings.json"
SECTIONS = (("description", ""), ("key_responsibilities", "key_responsibilities_header"),
            ("skills_knowledge_expertise", "skills_knowledge_expertise_header"), ("benefits", "benefits_header"))


def fetch(board: str, client: httpx.Client | None = None) -> list[Job]:
    data = get_json(URL.format(board=board), client=client)
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        raise BoardError("pinpoint: unexpected payload shape")
    jobs = []
    for j in data["data"]:
        try:
            ext = str(j["id"])
            parts = []
            for key, header in SECTIONS:
                text = html_to_text(j.get(key) or "")
                if text:
                    parts.append(f"{j.get(header) or ''}\n{text}".strip())
            loc = j.get("location") or {}
            # City then province, without repeats ("Newcastle", not "Newcastle, Newcastle").
            raw = ", ".join(dict.fromkeys(x for x in (loc.get("city") or loc.get("name"), loc.get("province")) if x))
            dept = ((j.get("job") or {}).get("department") or {}).get("name") or ""
            jobs.append(Job(
                id=job_id(Ats.PINPOINT.value, board, ext), ats=Ats.PINPOINT.value, board=board, external_id=ext,
                company=board, title=j["title"].strip(), url=j["url"], location_raw=raw,
                country=country_from_location(raw), remote=remote_kind(j.get("workplace_type") or ""),
                department=dept, employment_type=j.get("employment_type_text") or "",
                description="\n\n".join(parts)[:DESCRIPTION_LIMIT],
            ))
        except (KeyError, TypeError, AttributeError) as exc:
            raise BoardError(f"pinpoint: malformed job: {exc!r}") from exc
    return jobs
