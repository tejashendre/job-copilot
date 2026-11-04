"""Form pre-read (ARCH 7, slice 3.3): read what an application form asks, and flag knockout questions.

Greenhouse exposes questions at `?questions=true` (verified working). The system only reads; it never
answers or submits. A knockout question caps the visa verdict at CHECK, never closes a job.
"""

from __future__ import annotations

import re

import httpx

from jobcopilot import config
from jobcopilot.models import Job, Visa

GREENHOUSE_URL = "https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{external_id}?questions=true"


def parse_greenhouse(payload: dict) -> list[dict]:
    """[{"label", "required", "kind"}] from a Greenhouse job payload fetched with questions=true."""
    out = []
    for q in (payload.get("questions") or []) + (payload.get("location_questions") or []):
        label = (q.get("label") or "").strip()
        if not label:
            continue
        kinds = [f.get("type", "") for f in q.get("fields") or []]
        out.append({"label": label, "required": bool(q.get("required")), "kind": kinds[0] if kinds else ""})
    return out


def knockouts(questions: list[dict], patterns: list[str] | None = None) -> list[str]:
    """Labels of required questions matching a knockout pattern from config."""
    regs = [re.compile(p, re.I) for p in (patterns if patterns is not None else config.knockout_patterns())]
    return [q["label"] for q in questions if q["required"] and any(r.search(q["label"]) for r in regs)]


def read_form(job: Job, client: httpx.Client) -> list[dict] | None:
    """Questions of a Greenhouse job, or None for another ATS or a failed read (other ATS reads come later)."""
    if job.ats != "greenhouse":
        return None
    try:
        r = client.get(GREENHOUSE_URL.format(board=job.board, external_id=job.external_id), timeout=20)
        r.raise_for_status()
        return parse_greenhouse(r.json())
    except (httpx.HTTPError, ValueError):
        return None


def apply_knockout(job: Job, questions: list[dict]) -> Job:
    """Record the first knockout question and cap an OPEN verdict at CHECK. CLOSED stays CLOSED."""
    found = knockouts(questions)
    if found:
        job.knockout_question = found[0]
        if job.visa == Visa.OPEN.value:
            job.visa = Visa.CHECK.value
            job.visa_reason = (job.visa_reason + "; " if job.visa_reason else "") + f"form asks: {found[0]}"
    return job
