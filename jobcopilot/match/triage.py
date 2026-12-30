"""S2 triage (ARCH 6, slice 3.2): a requirement map per job from a cheap LLM, plus an evaluation harness.

Only the public-safe capability profile and the job's title and posting text go to a provider.
Soft requirements (years, degree, preferred qualifications, tools) never block a job: the verdict
ignores them even if the model marks one HARD-MISSING.
"""

from __future__ import annotations

import csv
import re
from collections import Counter
from functools import lru_cache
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
Use only the profile as evidence. Never invent experience. Reply with a JSON object {{"items": [{{"id", "requirements": [{{"text", "kind", "status"}}]}}]}} and nothing else.

CANDIDATE PROFILE:
{profile}
"""


@lru_cache(maxsize=1)
def _guard_rules() -> dict:
    """Compiled patterns from config/triage_rules.yaml."""
    from jobcopilot import config

    raw = config.triage_rules()

    def comp(pats):
        return [re.compile(p, re.I) for p in pats or []]

    soft = raw.get("soft") or {}
    return {"legal": comp(raw.get("legal")), "language": comp(raw.get("language")),
            "preferred": comp(soft.get("preferred")), "degree": comp(soft.get("degree")),
            "years": comp(soft.get("years")), "filler": {w.lower() for w in raw.get("filler") or []}}


def _hits(pats: list[re.Pattern], text: str) -> bool:
    return any(p.search(text) for p in pats)


def _names_a_skill(text: str, rules: dict) -> bool:
    """True when a years requirement still names something once the years wording and filler words are gone."""
    for p in rules["years"]:
        text = p.sub(" ", text)
    words = [w for w in re.findall(r"[\w][\w+#.-]*", text.lower()) if w not in rules["filler"]]
    return bool(words)


def _guard_one(kind: str, text: str, rules: dict) -> str | None:
    """The guard tag for a requirement the model called `kind`, or None to leave it unchanged."""
    if kind != "hard" or _hits(rules["legal"], text):
        return None
    if _hits(rules["preferred"], text):
        return "soft: preferred"
    if _hits(rules["language"], text):
        return None
    if _hits(rules["degree"], text):
        return "soft: degree"
    if _hits(rules["years"], text):
        return "review: years" if _names_a_skill(text, rules) else "soft: years"
    return None


def guard(requirements: list[dict]) -> list[dict]:
    """Soft-requirement guard (config/triage_rules.yaml): relaxes "hard" labels the model gave to soft
    items. Legal needs are never changed. A changed item keeps the model's label in "model_kind" and
    the rule in "guard" ("soft: ..." now soft; "review: years" still hard, but a HARD-MISSING there
    means human review, not a block). Starts from "model_kind" when present, so running it again,
    or after a rule change, depends only on the model's answer and the current rules. Rule-based, no AI."""
    rules = _guard_rules()
    out = []
    for r in requirements:
        base = {k: v for k, v in r.items() if k not in ("guard", "model_kind")}
        model_kind = r.get("model_kind", r.get("kind"))
        base["kind"] = model_kind
        tag = _guard_one(model_kind, str(r.get("text") or ""), rules)
        if tag:
            base.update(model_kind=model_kind, guard=tag, kind="soft" if tag.startswith("soft") else "hard")
        out.append(base)
    return out


def verdict(requirements: list[dict]) -> str:
    """apply / maybe / no from a requirement map, after the guard. Soft requirements are ignored.
    A hard HARD-MISSING blocks, except under "review: years", which sends the job to review ("maybe")."""
    hard = [r for r in guard(requirements) if r.get("kind") == "hard"]
    if any(r.get("status") == "HARD-MISSING" and not str(r.get("guard", "")).startswith("review") for r in hard):
        return "no"
    if any(r.get("status") in ("BRIDGEABLE", "HARD-MISSING") for r in hard):
        return "maybe"
    return "apply"


def triage_key(job: Job, profile: str) -> str:
    """Cache key: changes when the job text or the profile changes."""
    return job_hash("s2", job.id, job.title, job.description[:TEXT_LIMIT], job_hash(profile))


def triage(router: Router, profile: str, jobs: list[Job], *, rung: int = 1, batch_size: int = 4) -> dict[str, dict]:
    # 4 per call: measured on Groq 18 Nov 2026, 8 postings exceed its output-tokens-per-minute limit in one request.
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
            reqs = guard(row["requirements"])
            out[job.id] = {"requirements": reqs, "verdict": verdict(reqs)}
    return out


MIN_LABELS = 30  # ARCH 6: the evaluation set is 30 jobs labelled by the owner


def read_labels(path: Path) -> tuple[dict[str, str], list[str]]:
    """({job_id: label}, ids whose labels disagreed over time). A later label is a correction,
    so the latest wins; the disagreeing ids are returned so they can be reviewed, never guessed."""
    history: dict[str, list[tuple[str, str]]] = {}
    with open(path, encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            jid, label = row.get("job_id", ""), (row.get("label") or "").strip().lower()
            if jid and label in ("apply", "maybe", "no"):
                history.setdefault(jid, []).append((row.get("labelled_at", ""), label))
    labels, conflicted = {}, []
    for jid, rows in history.items():
        rows.sort()
        labels[jid] = rows[-1][1]
        if len({lab for _, lab in rows}) > 1:
            conflicted.append(jid)
    return labels, sorted(conflicted)


def load_labels(path: Path) -> dict[str, str]:
    """{job_id: label}; a job labelled more than once keeps its latest label."""
    return read_labels(path)[0]


def evaluate(labels: dict[str, str], results: dict[str, dict], conflicted: list[str] | None = None) -> dict:
    """Agreement with the labels, plus the count of fitting jobs (apply/maybe) predicted "no"."""
    scored = [(labels[j], r["verdict"]) for j, r in results.items() if j in labels]
    agree = sum(1 for a, b in scored if a == b)
    wrongly_blocked = sum(1 for a, b in scored if a in ("apply", "maybe") and b == "no")
    false_positives = sum(1 for a, b in scored if a == "no" and b in ("apply", "maybe"))
    return {
        "labelled": len(labels),
        "scored": len(scored),
        "agree": agree,
        "agreement": round(agree / len(scored), 3) if scored else None,
        "fitting_blocked": wrongly_blocked,
        "false_positives": false_positives,
        "confusion": dict(Counter(scored)),
        "conflicted_labels": len(conflicted or []),
        "scored_without_conflicts": sum(1 for j in results if j in labels and j not in (conflicted or [])),
        "warning": f"only {len(labels)} labels, the set needs {MIN_LABELS}" if len(labels) < MIN_LABELS else "",
    }
