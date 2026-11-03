"""Refetch posting text where a list endpoint carries none (SmartRecruiters, Workday, BambooHR, Rippling)."""

from __future__ import annotations

import httpx

from jobcopilot.collect.common import BoardError, get_json, html_to_text
from jobcopilot.models import DESCRIPTION_LIMIT, Ats, Job

SR_POSTING = "https://api.smartrecruiters.com/v1/companies/{board}/postings/{id}"
SR_SECTIONS = ("companyDescription", "jobDescription", "qualifications", "additionalInformation")


def description_from_smartrecruiters(payload: dict) -> str:
    try:
        sections = payload["jobAd"]["sections"]
    except (KeyError, TypeError) as exc:
        raise BoardError(f"smartrecruiters: no jobAd sections: {exc!r}") from exc
    parts = []
    for name in SR_SECTIONS:
        section = sections.get(name) or {}
        text = html_to_text(section.get("text", ""), limit=DESCRIPTION_LIMIT)
        if text:
            parts.append(f"{section.get('title', '').strip()}\n{text}".strip())
    return "\n\n".join(parts)[:DESCRIPTION_LIMIT]


# ATSs whose list endpoint has no posting text: their S0-pass jobs wait for refetch_description.
REFETCH_ATS = frozenset({Ats.SMARTRECRUITERS.value, Ats.WORKDAY.value, Ats.BAMBOOHR.value, Ats.RIPPLING.value})


def description_from_workday(payload: dict) -> str:
    try:
        html = payload["jobPostingInfo"]["jobDescription"]
    except (KeyError, TypeError) as exc:
        raise BoardError(f"workday: no jobPostingInfo.jobDescription: {exc!r}") from exc
    return html_to_text(html or "", limit=DESCRIPTION_LIMIT)


def refetch_description(job: Job, client: httpx.Client | None = None) -> str:
    """Posting text for a job whose description is empty. Raises BoardError on failure."""
    if job.ats == Ats.WORKDAY.value:
        from jobcopilot.collect.ats.workday import base_url

        return description_from_workday(get_json(base_url(job.board) + job.external_id, client=client))
    if job.ats == Ats.BAMBOOHR.value:
        from jobcopilot.collect.ats.bamboohr import DETAIL

        payload = get_json(DETAIL.format(board=job.board, id=job.external_id), client=client)
        try:
            html = payload["result"]["jobOpening"]["description"]
        except (KeyError, TypeError) as exc:
            raise BoardError(f"bamboohr: no jobOpening.description: {exc!r}") from exc
        return html_to_text(html or "", limit=DESCRIPTION_LIMIT)
    if job.ats == Ats.RIPPLING.value:
        from jobcopilot.collect.ats.rippling import DETAIL, description_from_detail

        return description_from_detail(get_json(DETAIL.format(board=job.board, uuid=job.external_id), client=client))
    if job.ats != Ats.SMARTRECRUITERS.value:
        return job.description
    payload = get_json(SR_POSTING.format(board=job.board, id=job.external_id), client=client)
    return description_from_smartrecruiters(payload)
