"""S2 triage (ARCH 6, slice 3.2): a requirement map per job from a cheap LLM, plus an evaluation harness.

Only the public-safe capability profile and the job's title and posting text go to a provider.
Soft requirements (years, degree, preferred qualifications, tools) never block a job: the verdict
ignores them even if the model marks one HARD-MISSING.
"""

from __future__ import annotations

import csv
from collections import Counter
from pathlib import Path

from jobcopilot.ai.router import Router, job_hash
from jobcopilot.models import Job

STATUSES = ("PROVEN", "TRANSFERABLE", "BRIDGEABLE", "HARD-MISSING")
KINDS = ("hard", "soft")
TEXT_LIMIT = 1500  # characters of posting text sent per job

ITEM_SCHEMA = {
    "type": "object",
    "required": ["id", "requirements"],
    "properties": {
        "id": {"type": "string"},
        "requirements": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["text", "kind", "status"],
                "properties": {
                    "text": {"type": "string"},
                    "kind": {"type": "string", "enum": list(KINDS)},
                    "status": {"type": "string", "enum": list(STATUSES)},
                },
            },
        },
    },
}

SYSTEM_TEMPLATE = """You triage job postings against a candidate profile.
Input is a JSON list of {{"id", "text"}}. For each posting list its requirements and, for each, give:
- kind: "hard" only for a legal, language or licence need or a core skill without which the work cannot be done; "soft" for years of experience, degree, preferred or nice-to-have items and tools.
- status: PROVEN (profile shows it), TRANSFERABLE (adjacent proof), BRIDGEABLE (learnable in 90 days), HARD-MISSING (absent and not learnable soon).
Use only the profile as evidence. Never invent experience. Reply with a JSON array of {{"id", "requirements": [{{"text", "kind", "status"}}]}} and nothing else.

CANDIDATE PROFILE:
{profile}
"""


def verdict(requirements: list[dict]) -> str:
    """apply / maybe / no from a requirement map. Soft requirements are ignored."""
    hard = [r for r in requirements if r.get("kind") == "hard"]
    if any(r.get("status") == "HARD-MISSING" for r in hard):
        return "no"
    if any(r.get("status") == "BRIDGEABLE" for r in hard):
        return "maybe"
    return "apply"


def triage_key(job: Job, profile: str) -> str:
    """Cache key: changes when the job text or the profile changes."""
    return job_hash("s2", job.id, job.title, job.description[:TEXT_LIMIT], job_hash(profile))


def triage(router: Router, profile: str, jobs: list[Job], *, rung: int = 1, batch_size: int = 8) -> dict[str, dict]:
    """Return {job.id: {"requirements": [...], "verdict": str}} for jobs the router could answer.
    Jobs left out (quotas spent) wait for the next run."""
    system = SYSTEM_TEMPLATE.format(profile=profile)
    by_key = {triage_key(j, profile): j for j in jobs}
    items = [(k, f"{j.title}\n{j.description[:TEXT_LIMIT]}") for k, j in by_key.items()]
    rows = router.ask_batch(system, items, ITEM_SCHEMA, rung=rung, batch_size=batch_size)
    out: dict[str, dict] = {}
    for key, row in rows.items():
        job = by_key.get(key)
        if job is not None:
            reqs = row["requirements"]
            out[job.id] = {"requirements": reqs, "verdict": verdict(reqs)}
    return out


def load_labels(path: Path) -> dict[str, str]:
    """{job_id: label}. A job labelled more than once keeps its latest label."""
    latest: dict[str, tuple[str, str]] = {}
    with open(path, encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            jid, label = row.get("job_id", ""), (row.get("label") or "").strip().lower()
            if jid and label in ("apply", "maybe", "no"):
                stamp = row.get("labelled_at", "")
                if jid not in latest or stamp >= latest[jid][0]:
                    latest[jid] = (stamp, label)
    return {j: v[1] for j, v in latest.items()}


def evaluate(labels: dict[str, str], results: dict[str, dict]) -> dict:
    """Agreement with the labels, plus the count of fitting jobs (apply/maybe) predicted "no"."""
    scored = [(labels[j], r["verdict"]) for j, r in results.items() if j in labels]
    agree = sum(1 for a, b in scored if a == b)
    wrongly_blocked = sum(1 for a, b in scored if a in ("apply", "maybe") and b == "no")
    return {
        "labelled": len(labels),
        "scored": len(scored),
        "agree": agree,
        "agreement": round(agree / len(scored), 3) if scored else None,
        "fitting_blocked": wrongly_blocked,
        "confusion": dict(Counter(scored)),
    }
