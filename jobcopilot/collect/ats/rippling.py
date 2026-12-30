"""Rippling boards: GET https://api.rippling.com/platform/api/ats/v1/board/{board}/jobs (public JSON the
ats.rippling.com careers page calls). One row per job and location, so rows are deduplicated on uuid.
The list has no posting text; S0-pass jobs get it from .../jobs/{uuid} in the refetch stage."""

from __future__ import annotations

import httpx

from jobcopilot.collect.common import (
    BoardError,
    country_from_location,
    get_json,
    html_to_text,
)
from jobcopilot.models import DESCRIPTION_LIMIT, Ats, Job, job_id

URL = "https://api.rippling.com/platform/api/ats/v1/board/{board}/jobs"
DETAIL = URL + "/{uuid}"


def description_from_detail(payload: dict) -> str:
    try:
        sections = payload["description"]
    except (KeyError, TypeError) as exc:
        raise BoardError(f"rippling: no description: {exc!r}") from exc
    parts = [html_to_text(sections.get(k) or "") for k in ("role", "company")]
    return "\n\n".join(p for p in parts if p)[:DESCRIPTION_LIMIT]


def fetch(board: str, client: httpx.Client | None = None) -> list[Job]:
    data = get_json(URL.format(board=board), client=client)
    if not isinstance(data, list):
        raise BoardError("rippling: unexpected payload shape")
    jobs: dict[str, Job] = {}
    for j in data:
        try:
            ext = str(j["uuid"])
            label = (j.get("workLocation") or {}).get("label") or ""
            if ext in jobs:   # same job, another location
                if label and label not in jobs[ext].location_raw:
                    jobs[ext].location_raw += f"; {label}"
                continue
            jobs[ext] = Job(
                id=job_id(Ats.RIPPLING.value, board, ext), ats=Ats.RIPPLING.value, board=board, external_id=ext,
                company=board, title=j["name"].strip(), url=j["url"], location_raw=label,
                country=country_from_location(label), remote="remote" if "remote" in label.lower() else "",
                department=(j.get("department") or {}).get("label") or "", description="",
            )
        except (KeyError, TypeError, AttributeError) as exc:
            raise BoardError(f"rippling: malformed job: {exc!r}") from exc
    return list(jobs.values())
