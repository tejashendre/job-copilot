"""S2 run (ARCH 6, slice 3.2/3.3): triage and form pre-read for the best jobs of a finished collect.

Reads data/jobs_live.jsonl as a stream, takes the top `limit` S0-pass jobs by s1_score whose visa is
not CLOSED, and writes sidecar files so the main job file is never rewritten:
  data/s2.jsonl    {"id", "requirements", "verdict"}  one row per triaged job (latest wins)
  data/forms.jsonl {"id", "questions", "knockout"}    one row per Greenhouse or Recruitee job read
Jobs the router cannot answer today (quotas spent) wait for the next run; results are cached.
A knockout found here reaches the published site file at once (OPEN capped at CHECK) and the working
file at the next collect, which reads forms.jsonl (pipeline.collect).
"""

from __future__ import annotations

import heapq
import json
from collections import Counter
from pathlib import Path

import httpx

from jobcopilot.ai.router import Router
from jobcopilot.collect.runner import iter_jobs
from jobcopilot.match import forms, triage
from jobcopilot.collect.publish import SITE_FILE
from jobcopilot.models import Job


def top_jobs(path: Path, limit: int) -> list[Job]:
    """The best `limit` jobs worth a model call, streamed so memory stays flat."""
    eligible = (j for j in iter_jobs(path) if j.s0_pass and j.visa != "CLOSED")
    return heapq.nlargest(limit, eligible, key=lambda j: (j.s1_score, j.id))


def _load_rows(path: Path) -> dict[str, dict]:
    rows: dict[str, dict] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
                rows[row["id"]] = row
            except (ValueError, KeyError):
                continue
    return rows


def _write_rows(path: Path, rows: dict[str, dict]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for _, r in sorted(rows.items())), encoding="utf-8")
    tmp.replace(path)


def run(data_dir: Path, router: Router, profile: str, *, limit: int = 200, client: httpx.Client | None = None) -> dict:
    jobs = top_jobs(data_dir / "jobs_live.jsonl", limit)
    s2_path, forms_path = data_dir / "s2.jsonl", data_dir / "forms.jsonl"
    s2 = _load_rows(s2_path)
    results = triage.triage(router, profile, jobs)
    for jid, r in results.items():
        s2[jid] = {"id": jid, **r}
    form_rows = _load_rows(forms_path)
    read = 0
    if client is not None:
        boards: dict = {}
        for j in jobs:
            if j.ats not in forms.FORM_ATS or j.id in form_rows:
                continue
            qs = forms.read_form(j, client, boards)
            if qs is not None:
                form_rows[j.id] = {"id": j.id, "questions": qs, "knockout": forms.knockouts(qs)}
                read += 1
    _write_rows(s2_path, s2)
    _write_rows(forms_path, form_rows)
    _cap_site_file(data_dir / SITE_FILE, form_rows)
    return {"candidates": len(jobs), "triaged": len(results), "waiting": len(jobs) - len(results),
            "forms_read": read, "knockouts": sum(1 for r in form_rows.values() if r["knockout"])}


def rescore(data_dir: Path, labels: dict[str, str] | None = None, conflicted: list[str] | None = None) -> dict:
    """Recompute every stored S2 verdict from its stored requirement map with the current rules
    (the soft-requirement guard included) and rewrite data/s2.jsonl. No AI call. Returns the verdict
    changes, the jobs moved off "no", and agreement with the labels before and after."""
    s2_path = data_dir / "s2.jsonl"
    s2 = _load_rows(s2_path)
    before = {jid: {"verdict": r.get("verdict")} for jid, r in s2.items()}
    changes: Counter = Counter()
    guarded = 0
    for jid, r in s2.items():
        reqs = triage.guard(r.get("requirements") or [])
        guarded += sum(1 for q in reqs if q.get("guard"))
        new = triage.verdict(reqs)
        if new != r.get("verdict"):
            changes[f"{r.get('verdict')} -> {new}"] += 1
        s2[jid] = {**r, "requirements": reqs, "verdict": new}
    if s2:
        _write_rows(s2_path, s2)
    after = {jid: {"verdict": r["verdict"]} for jid, r in s2.items()}
    out = {"stored": len(s2), "requirements_guarded": guarded, "verdict_changes": dict(changes),
           "no_before": sum(1 for r in before.values() if r["verdict"] == "no"),
           "no_after": sum(1 for r in after.values() if r["verdict"] == "no")}
    if labels:
        out["labels_before"] = triage.evaluate(labels, before, conflicted)
        out["labels_after"] = triage.evaluate(labels, after, conflicted)
    return out


def _cap_site_file(path: Path, form_rows: dict[str, dict]) -> int:
    """Apply the knockouts to the published file now, so the site does not show OPEN for a day
    where the form asks about the right to work. Returns the jobs changed."""
    if not path.exists():
        return 0
    jobs = list(iter_jobs(path))
    changed = 0
    for j in jobs:
        row = form_rows.get(j.id)
        if row and row.get("knockout") and not j.knockout_question:
            forms.apply_knockout(j, row["questions"])
            changed += 1
    if changed:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text("".join(json.dumps(j.to_dict(), ensure_ascii=False, sort_keys=True) + "\n" for j in jobs),
                       encoding="utf-8")
        tmp.replace(path)
    return changed
