"""Form pre-read (ARCH 7, slice 3.3): read what an application form asks, and flag knockout questions.

Greenhouse exposes questions at `?questions=true` (verified working). Recruitee carries each offer's
`open_questions` in the public offers list the collector already reads (seen in the saved real response,
tests/fixtures/ats/recruitee_bunq.json); its "infobox" entries are statements, not questions, and one
that speaks of the right to work is shown like a knockout. Ashby returns each posting's application form
from the public GraphQL endpoint its own job pages use (verified 20 Nov 2026 on Linear, Notion, PostHog and
OpenAI postings; saved real response tests/fixtures/ats/ashby_form_notion.json). No other ATS is read: none
of their public form endpoints has been verified. The system only reads; it never answers or submits. A knockout question
caps the visa verdict at CHECK, never closes a job.
"""

from __future__ import annotations

import re

import httpx

from jobcopilot import config
from jobcopilot.collect.common import html_to_text
from jobcopilot.models import Job, Visa

FORM_ATS = ("greenhouse", "recruitee", "ashby")   # the ATSs whose forms can be read
RECRUITEE_URL = "https://{board}.recruitee.com/api/offers/"
GREENHOUSE_URL = "https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{external_id}?questions=true"
ASHBY_URL = "https://jobs.ashbyhq.com/api/non-user-graphql?op=ApiJobPosting"
ASHBY_QUERY = ("query ApiJobPosting($organizationHostedJobsPageName: String!, $jobPostingId: String!) { "
               "jobPosting(organizationHostedJobsPageName: $organizationHostedJobsPageName, jobPostingId: $jobPostingId) { "
               "id applicationForm { sections { fieldEntries { ... on FormFieldEntry { isRequired field } } } } } }")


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


def parse_recruitee(payload: dict) -> dict[str, list[dict]]:
    """Offer id -> [{"label", "required", "kind"}] from a Recruitee offers list."""
    out: dict[str, list[dict]] = {}
    for offer in payload.get("offers") or []:
        questions = []
        for q in offer.get("open_questions") or []:
            label = " ".join(html_to_text(q.get("body") or "").split())
            if label:
                questions.append({"label": label, "required": bool(q.get("required")), "kind": q.get("kind") or ""})
        out[str(offer.get("id"))] = questions
    return out


def parse_ashby(payload: dict) -> list[dict]:
    """[{"label", "required", "kind"}] from an Ashby ApiJobPosting GraphQL response."""
    form = (((payload.get("data") or {}).get("jobPosting") or {}).get("applicationForm")) or {}
    out = []
    for section in form.get("sections") or []:
        for entry in section.get("fieldEntries") or []:
            field = entry.get("field") or {}
            label = " ".join((field.get("title") or "").split())
            if label and not field.get("isDeactivated"):
                out.append({"label": label, "required": bool(entry.get("isRequired")), "kind": field.get("type") or ""})
    return out


def knockouts(questions: list[dict], patterns: list[str] | None = None) -> list[str]:
    """Labels of required questions matching a knockout pattern from config, and of statements
    (Recruitee "infobox") matching one: a form that says who may work there is shown, required or not."""
    regs = [re.compile(p, re.I) for p in (patterns if patterns is not None else config.knockout_patterns())]
    return [q["label"] for q in questions
            if (q["required"] or q.get("kind") == "infobox") and any(r.search(q["label"]) for r in regs)]


def read_form(job: Job, client: httpx.Client, boards: dict[str, dict[str, list[dict]]] | None = None) -> list[dict] | None:
    """Questions of a Greenhouse, Recruitee or Ashby job, or None for another ATS or a failed read.
    `boards` keeps each Recruitee board's list for the run: one request serves all of its jobs."""
    if job.ats == "recruitee":
        boards = boards if boards is not None else {}
        if job.board not in boards:
            try:
                r = client.get(RECRUITEE_URL.format(board=job.board), timeout=20)
                r.raise_for_status()
                boards[job.board] = parse_recruitee(r.json())
            except (httpx.HTTPError, ValueError, AttributeError):
                return None
        return boards[job.board].get(job.external_id)
    if job.ats == "ashby":
        body = {"operationName": "ApiJobPosting", "query": ASHBY_QUERY,
                "variables": {"organizationHostedJobsPageName": job.board, "jobPostingId": job.external_id}}
        try:
            r = client.post(ASHBY_URL, json=body, timeout=20)
            r.raise_for_status()
            payload = r.json()
        except (httpx.HTTPError, ValueError):
            return None
        if not isinstance(payload, dict) or payload.get("errors") or not (payload.get("data") or {}).get("jobPosting"):
            return None
        return parse_ashby(payload)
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


def load_rows(path) -> dict[str, list[dict]]:
    """Job id -> questions from data/forms.jsonl (written by the S2 run); {} when there is no file."""
    import json
    out: dict[str, list[dict]] = {}
    if path.exists():
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    row = json.loads(line)
                    out[row["id"]] = row["questions"]
                except (ValueError, KeyError, TypeError):
                    continue
    return out
