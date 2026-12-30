"""S3 dossier (ARCH 7, slice 3.3): for the best jobs that S2 did not rule out, a strong free model
drafts a fit map, three value-pitch options with a question version, and a reach plan.

What goes to the provider: the public-safe capability profile, the job's title, company and posting
text, and the S2 requirement map. Nothing else. What comes back is a draft for the owner to edit:
  - every pitch is a hypothesis to test in the first conversation, never a claim;
  - the reach plan names roles and public places to look, never a person (none is known);
  - a dossier that mentions work authorisation, visas or sponsorship anywhere is thrown away, so no
    generated text can misstate that status (owner's rule). The visa verdict stays with the visa engine.
Follow-ups (day 5 and day 12, then stop) are fixed by the architecture and added here, not generated.

Sidecar file, so the working file is never rewritten: data/dossiers.jsonl, one row per job (latest wins).
"""

from __future__ import annotations

import heapq
import json
import re
from pathlib import Path

from jobcopilot import config
from jobcopilot.ai.router import AllQuotasSpent, Router, job_hash
from jobcopilot.collect.runner import iter_jobs
from jobcopilot.match.triage import STATUSES
from jobcopilot.models import Job

RUNG = 2             # the strong free models (ARCH 6)
TEXT_LIMIT = 2000    # characters of posting text sent per job: what the working file stores
FOLLOW_UP_DAYS = (5, 12)
PITCHES = 3
DEFAULT_LIMIT = 30   # ARCH 6: about 30 best jobs a day
WORTH = ("apply", "maybe")   # S2 verdicts that earn a dossier

SCHEMA = {
    "type": "object",
    "required": ["fit", "pitches", "question", "reach", "proof_of_work"],
    "properties": {
        "fit": {"type": "array", "items": {
            "type": "object", "required": ["requirement", "status", "evidence", "talking_point"],
            "properties": {"requirement": {"type": "string"}, "status": {"type": "string", "enum": list(STATUSES)},
                           "evidence": {"type": "string"}, "talking_point": {"type": "string"}}}},
        "pitches": {"type": "array", "items": {"type": "string"}},
        "question": {"type": "string"},
        "reach": {"type": "array", "items": {
            "type": "object", "required": ["who", "where", "angle"],
            "properties": {"who": {"type": "string"}, "where": {"type": "string"}, "angle": {"type": "string"}}}},
        "proof_of_work": {"type": "string"},
    },
}

SYSTEM_TEMPLATE = """You prepare a job-application dossier for a candidate. Use ONLY the candidate profile below as evidence.
Never invent experience, numbers, dates, employers, people's names or facts about the hiring company.
Never mention work authorisation, visas, sponsorship, residence or citizenship: that is handled elsewhere.
Input is a JSON object with the posting ("title", "company", "text") and "requirements" (each with a status).
Reply with one JSON object and nothing else:
- "fit": one entry per requirement given: {{"requirement", "status" (copy it), "evidence": the profile line that supports it, or for BRIDGEABLE a 30/60/90-day plan, or "" when there is none, "talking_point": one sentence the candidate could say}}.
- "pitches": exactly 3 different options, each one sentence in this form: "You are hiring because [problem the posting shows]. In 90 days I would [deliverable], the way I [proof from the profile]."
- "question": the strongest pitch turned into one open question for a first message.
- "reach": 3 to 5 entries {{"who": a role (hiring manager for this team, a team member, the recruiter), never a named person, "where": a public place to find that role (the company's team page, LinkedIn search by title, the posting itself), "angle": what to open with}}. Put first any warm path through an employer or school named in the profile.
- "proof_of_work": one small piece of work the candidate could make and send, tied to the posting.

CANDIDATE PROFILE:
{profile}
"""

# A draft that touches any of this is discarded. The knockout patterns come from config/visa_rules.yaml.
_STATUS_WORDS = r"\bvisas?\b|sponsor|citizen|work permit|residence permit|right to work|blue card"


def _guard() -> re.Pattern:
    return re.compile("|".join([_STATUS_WORDS, *config.knockout_patterns()]), re.I)


def _texts(d: dict):
    yield from d["pitches"]
    yield d["question"]
    yield d["proof_of_work"]
    for f in d["fit"]:
        yield f["evidence"]
        yield f["talking_point"]
    for r in d["reach"]:
        yield from (r["who"], r["where"], r["angle"])


def check(dossier: dict, guard: re.Pattern | None = None) -> str:
    """Why a draft is refused, or "" when it can be kept."""
    if len(dossier["pitches"]) != PITCHES or not all(p.strip() for p in dossier["pitches"]):
        return f"needs exactly {PITCHES} pitches"
    if not dossier["question"].strip() or not dossier["reach"]:
        return "question or reach plan missing"
    guard = guard or _guard()
    if any(guard.search(t) for t in _texts(dossier)):
        return "mentions work authorisation, a visa or sponsorship"
    return ""


def dossier_key(job: Job, requirements: list[dict], profile: str) -> str:
    """Cache key: changes when the job text, its requirement map or the profile changes."""
    return job_hash("s3", job.id, job.title, job.description[:TEXT_LIMIT],
                    json.dumps(requirements, sort_keys=True), job_hash(profile))


def build(router: Router, profile: str, job: Job, requirements: list[dict]) -> tuple[dict | None, str]:
    """(dossier, "") or (None, reason). Raises AllQuotasSpent when no rung-2 provider can answer today."""
    user = json.dumps({"title": job.title, "company": job.company, "text": job.description[:TEXT_LIMIT],
                       "requirements": [{"text": r.get("text", ""), "status": r.get("status", "")} for r in requirements]},
                      ensure_ascii=False)
    out = router.ask(SYSTEM_TEMPLATE.format(profile=profile), user, SCHEMA, rung=RUNG,
                     key=dossier_key(job, requirements, profile))
    reason = check(out)
    if reason:
        return None, reason
    return {**out, "follow_up_days": list(FOLLOW_UP_DAYS),
            "note": "Draft. Each pitch is a hypothesis to test in the first conversation."}, ""


def _rows(path: Path) -> dict[str, dict]:
    rows: dict[str, dict] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").split("\n"):   # not splitlines(): U+2028 inside JSON strings
            try:
                row = json.loads(line)
                rows[row["id"]] = row
            except (ValueError, KeyError, TypeError):
                continue
    return rows


def run(data_dir: Path, router: Router, profile: str, *, limit: int = DEFAULT_LIMIT) -> dict:
    """Dossiers for the best `limit` live jobs with an S2 verdict of apply or maybe and no dossier yet."""
    s2 = {i: r for i, r in _rows(data_dir / "s2.jsonl").items() if r.get("verdict") in WORTH}
    path = data_dir / "dossiers.jsonl"
    have = _rows(path)
    todo = (j for j in iter_jobs(data_dir / "jobs_live.jsonl")
            if j.id in s2 and j.s0_pass and j.visa != "CLOSED" and j.status == "live"
            and have.get(j.id, {}).get("key") != dossier_key(j, s2[j.id].get("requirements") or [], profile))
    jobs = heapq.nlargest(limit, todo, key=lambda j: (j.s1_score, j.id))
    written = waiting = 0
    refused: list[str] = []
    for n, j in enumerate(jobs):
        reqs = s2[j.id].get("requirements") or []
        try:
            dossier, reason = build(router, profile, j, reqs)
        except AllQuotasSpent:
            waiting = len(jobs) - n
            break
        if dossier is None:
            refused.append(f"{j.id}: {reason}")
            continue
        have[j.id] = {"id": j.id, "key": dossier_key(j, reqs, profile), "title": j.title, "company": j.company,
                      **dossier}
        written += 1
    if written:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for _, r in sorted(have.items())), encoding="utf-8")
        tmp.replace(path)
    return {"candidates": len(jobs), "written": written, "waiting": waiting, "refused": refused, "total": len(have)}
