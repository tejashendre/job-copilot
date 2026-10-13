"""Refetch posting text where a list endpoint carries none (SmartRecruiters)."""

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


def refetch_description(job: Job, client: httpx.Client | None = None) -> str:
    """Posting text for a job whose description is empty. Raises BoardError on failure."""
    if job.ats != Ats.SMARTRECRUITERS.value:
        return job.description
    payload = get_json(SR_POSTING.format(board=job.board, id=job.external_id), client=client)
    return description_from_smartrecruiters(payload)
