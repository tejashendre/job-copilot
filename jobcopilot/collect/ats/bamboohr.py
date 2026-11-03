"""BambooHR career sites: GET https://{board}.bamboohr.com/careers/list (public JSON the careers page calls).
The list has no posting text; S0-pass jobs get it from /careers/{id}/detail in the refetch stage.
A board that does not exist redirects to an HTML page: that is a BoardError, never an empty board."""

from __future__ import annotations

import httpx

from jobcopilot.collect.common import (
    BoardError,
    country_from_location,
    country_iso,
    get_json,
)
from jobcopilot.models import Ats, Job, job_id

URL = "https://{board}.bamboohr.com/careers/list"
DETAIL = "https://{board}.bamboohr.com/careers/{id}/detail"


def _location(j: dict) -> tuple[str, str]:
    ats_loc, loc = j.get("atsLocation") or {}, j.get("location") or {}
    parts = [ats_loc.get("city") or loc.get("city"), ats_loc.get("state") or ats_loc.get("province") or loc.get("state"),
             ats_loc.get("country")]
    raw = ", ".join(p for p in parts if p)
    return raw, country_iso(ats_loc.get("country") or "") or country_from_location(raw)


def fetch(board: str, client: httpx.Client | None = None) -> list[Job]:
    data = get_json(URL.format(board=board), client=client)
    if not isinstance(data, dict) or not isinstance(data.get("result"), list):
        raise BoardError("bamboohr: unexpected payload shape")
    jobs = []
    for j in data["result"]:
        try:
            ext = str(j["id"])
            raw, country = _location(j)
            remote = "remote" if j.get("isRemote") or str(j.get("locationType")) == "1" else \
                "hybrid" if str(j.get("locationType")) == "2" else ""
            jobs.append(Job(
                id=job_id(Ats.BAMBOOHR.value, board, ext), ats=Ats.BAMBOOHR.value, board=board, external_id=ext,
                company=board, title=j["jobOpeningName"].strip(), url=f"https://{board}.bamboohr.com/careers/{ext}",
                location_raw=raw, country=country, remote=remote, department=j.get("departmentLabel") or "",
                employment_type=j.get("employmentStatusLabel") or "", description="",
            ))
        except (KeyError, TypeError, AttributeError) as exc:
            raise BoardError(f"bamboohr: malformed job: {exc!r}") from exc
    return jobs
