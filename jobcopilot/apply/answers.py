"""Long form answers drafted from the dossier (ARCH 8, slice 6.2).

For a job with an S3 dossier (data/dossiers.jsonl) and known form questions (data/forms.jsonl), a strong free
model drafts each free-text question that the owner's own files do not answer. What goes to the provider:
the public-safe capability profile, the job's title, company and posting text, the dossier, and the question
labels. Nothing else.

Rules that hold whatever the model writes:
  - a question about the right to work, a visa or sponsorship is never sent and never drafted: the pack
    answers it only from config/eligibility.yaml;
  - a question matched by config/answers.yaml is never sent: the owner's own answer is used;
  - a draft that mentions work authorisation, a visa or sponsorship is thrown away;
  - a draft holding a number that is not in the capability profile is thrown away (no invented metric);
  - every draft is shown as a draft to edit. Nothing is submitted.

Sidecar file, so the working file is never rewritten: data/answer_drafts.jsonl, one row per job (latest wins).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from jobcopilot import config
from jobcopilot.ai.router import AllQuotasSpent, Router, job_hash
from jobcopilot.collect.runner import iter_jobs
from jobcopilot.dossier.build import TEXT_LIMIT, _guard, _rows
from jobcopilot.match import forms
from jobcopilot.models import Job

RUNG = 2                 # the strong free models (ARCH 6)
DEFAULT_LIMIT = 30       # jobs per run, the same budget as the dossier
MAX_WORDS = 180          # asked of the model; a longer draft is kept for the owner to shorten
NOTE = "Draft from your dossier. Edit before use: check every claim against your own record."

SCHEMA = {
    "type": "object",
    "required": ["answers"],
    "properties": {"answers": {"type": "array", "items": {
        "type": "object", "required": ["question", "answer"],
        "properties": {"question": {"type": "string"}, "answer": {"type": "string"}}}}},
}

SYSTEM_TEMPLATE = """You draft answers to job-application form questions for a candidate. Use ONLY the candidate profile and the dossier given as evidence.
Never invent experience, numbers, dates, employers, people's names or facts about the hiring company. Use a number only if it appears in the profile.
Never mention work authorisation, visas, sponsorship, residence or citizenship: that is handled elsewhere.
Input is a JSON object with the posting ("title", "company", "text"), the "dossier" (fit map and pitches) and "questions" (a list of labels).
Reply with one JSON object and nothing else: {{"answers": [{{"question": the label exactly as given, "answer": a first-person answer of at most {words} words}}]}}, one entry per question.
Where the profile holds no evidence for a question, answer "" rather than guess.

CANDIDATE PROFILE:
{profile}
"""

_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


def _standard_patterns() -> list[re.Pattern]:
    return [re.compile(m, re.I) for a in (config.answers().get("standard_answers") or []) for m in a.get("match") or []]


def long_questions(questions: list[dict]) -> list[str]:
    """Labels a model may draft: not a right-to-work question, not one the owner's answers.yaml covers,
    not a statement (Recruitee infobox), not a choice field (a yes/no is the owner's to pick)."""
    guard = _guard()
    standard = _standard_patterns()
    out = []
    for q in questions:
        label = str(q.get("label") or "").strip()
        kind = str(q.get("kind") or "")
        if not label or kind in ("infobox", "boolean", "multi_value_single_select", "multi_value_multi_select",
                                 "input_file", "input_hidden", "multi_choice", "single_choice", "dropdown", "file", "date"):
            continue
        if guard.search(label) or any(p.search(label) for p in standard):
            continue
        out.append(label)
    return out


def check(answer: str, profile: str, guard: re.Pattern | None = None) -> str:
    """Why a draft is refused, or "" when it can be kept."""
    guard = guard or _guard()
    if guard.search(answer):
        return "mentions work authorisation, a visa or sponsorship"
    known = set(_NUMBER.findall(profile))
    for n in _NUMBER.findall(answer):
        if n not in known:
            return f"holds the number {n}, which is not in the capability profile"
    return ""


def drafts_key(job: Job, dossier: dict, labels: list[str], profile: str) -> str:
    """Cache key: changes when the job text, the dossier, the questions or the profile changes."""
    return job_hash("s4", job.id, job.title, job.description[:TEXT_LIMIT], dossier.get("key", ""),
                    json.dumps(labels), job_hash(profile))


def draft(router: Router, profile: str, job: Job, dossier: dict, labels: list[str]) -> tuple[dict[str, str], list[str]]:
    """({label: answer}, refused reasons). Raises AllQuotasSpent when no rung-2 provider can answer today."""
    if not labels:
        return {}, []
    user = json.dumps({"title": job.title, "company": job.company, "text": job.description[:TEXT_LIMIT],
                       "dossier": {k: dossier.get(k) for k in ("fit", "pitches", "proof_of_work")},
                       "questions": labels}, ensure_ascii=False)
    out = router.ask(SYSTEM_TEMPLATE.format(profile=profile, words=MAX_WORDS), user, SCHEMA, rung=RUNG,
                     key=drafts_key(job, dossier, labels, profile))
    wanted, guard = set(labels), _guard()
    kept: dict[str, str] = {}
    refused: list[str] = []
    for row in out.get("answers") or []:
        label, text = str(row.get("question") or "").strip(), str(row.get("answer") or "").strip()
        if label not in wanted or not text:     # an unasked question or an empty answer is not kept
            continue
        reason = check(text, profile, guard)
        if reason:
            refused.append(f"{label}: {reason}")
            continue
        kept[label] = text.replace("\u2014", "-")
    return kept, refused


def run(data_dir: Path, router: Router, profile: str, *, limit: int = DEFAULT_LIMIT) -> dict:
    """Drafts for up to `limit` live jobs that have a dossier and known form questions, best S1 first."""
    dossiers = _rows(data_dir / "dossiers.jsonl")
    asked = forms.load_rows(data_dir / "forms.jsonl")
    path = data_dir / "answer_drafts.jsonl"
    have = _rows(path)
    todo = []
    for j in iter_jobs(data_dir / "jobs_live.jsonl"):
        if j.id not in dossiers or j.id not in asked or j.status != "live":
            continue
        labels = long_questions(asked[j.id])
        if labels and have.get(j.id, {}).get("key") != drafts_key(j, dossiers[j.id], labels, profile):
            todo.append((j.s1_score, j.id, j, labels))
    todo.sort(key=lambda t: (-t[0], t[1]))
    todo = todo[:limit]
    written = waiting = 0
    refused: list[str] = []
    for n, (_, _, j, labels) in enumerate(todo):
        try:
            kept, why = draft(router, profile, j, dossiers[j.id], labels)
        except AllQuotasSpent:
            waiting = len(todo) - n
            break
        refused += [f"{j.id}: {w}" for w in why]
        have[j.id] = {"id": j.id, "key": drafts_key(j, dossiers[j.id], labels, profile), "answers": kept,
                      "note": NOTE}
        written += 1
    if written:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for _, r in sorted(have.items())), encoding="utf-8")
        tmp.replace(path)
    return {"candidates": len(todo), "written": written, "waiting": waiting, "refused": refused, "total": len(have)}
