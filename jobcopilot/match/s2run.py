"""S2 run (ARCH 6, slice 3.2/3.3): triage and form pre-read for the best jobs of a finished collect.

Reads data/jobs_live.jsonl as a stream, takes the top `limit` S0-pass jobs by s1_score whose visa is
not CLOSED, and writes sidecar files so the main job file is never rewritten:
  data/s2.jsonl    {"id", "requirements", "verdict"}  one row per triaged job (latest wins)
  data/forms.jsonl {"id", "questions", "knockout"}    one row per Greenhouse job read
Jobs the router cannot answer today (quotas spent) wait for the next run; results are cached.
"""

from __future__ import annotations

import heapq
import json
from pathlib import Path

import httpx

from jobcopilot.ai.router import Router
from jobcopilot.collect.runner import iter_jobs
from jobcopilot.match import forms, triage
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
        for j in jobs:
            if j.ats != "greenhouse" or j.id in form_rows:
                continue
            qs = forms.read_form(j, client)
            if qs is not None:
                form_rows[j.id] = {"id": j.id, "questions": qs, "knockout": forms.knockouts(qs)}
                read += 1
    _write_rows(s2_path, s2)
    _write_rows(forms_path, form_rows)
    return {"candidates": len(jobs), "triaged": len(results), "waiting": len(jobs) - len(results),
            "forms_read": read, "knockouts": sum(1 for r in form_rows.values() if r["knockout"])}
