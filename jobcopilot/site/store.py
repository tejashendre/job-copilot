"""Flat-file access for the website. The site alone writes events.jsonl; it only reads job files:
site_jobs.jsonl (the published slim file) when present, else jobs_live.jsonl (a local full run)."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from jobcopilot import config
from jobcopilot.models import Event, Job

DECISIONS = {"applied": "applied", "saved": "saved", "skipped": "skipped"}
VISA_ORDER = {"OPEN": 0, "CHECK": 1, "CLOSED": 2, "": 3}


def events_path() -> Path:
    return Path(os.environ.get("JOBCOPILOT_EVENTS_PATH", "events.jsonl"))


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_jobs(data_dir: Path | None = None) -> list[Job]:
    folder = data_dir or config.DATA_DIR
    path = folder / "site_jobs.jsonl"
    if not path.exists():
        path = folder / "jobs_live.jsonl"
    if not path.exists():
        return []
    jobs = []
    for line in path.read_text(encoding="utf-8").split("\n"):  # not splitlines(): it also splits on U+2028 inside JSON strings
        if line.strip():
            jobs.append(Job.from_dict(json.loads(line)))
    return jobs


def read_events(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").split("\n"):  # not splitlines(): it also splits on U+2028 inside JSON strings
        if line.strip():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue  # a torn last line must not take the page down
    return out


def append_event(path: Path, event: Event) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": event.ts, "type": event.type, "job_id": event.job_id,
                             "payload": event.payload}, ensure_ascii=False) + "\n")


def last_visit(events: list[dict]) -> str:
    """Timestamp of the previous Today visit, from the last `shown` event with no job_id."""
    stamps = [e["ts"] for e in events if e.get("type") == "shown" and not e.get("job_id")]
    return max(stamps) if stamps else ""


def latest_decisions(events: list[dict]) -> dict[str, str]:
    """job_id -> last of applied | saved | skipped."""
    out: dict[str, str] = {}
    for e in events:
        if e.get("type") in DECISIONS and e.get("job_id"):
            out[e["job_id"]] = e["type"]
    return out


def today(jobs: list[Job], events: list[dict], *, include_seen: bool = False) -> list[Job]:
    """Live jobs that passed S0, undecided; new since the last visit unless include_seen.

    Order: visa OPEN first, then CHECK, then S1 score descending. CLOSED visa jobs are not shown.
    """
    since = last_visit(events)
    decided = latest_decisions(events)
    picked = [j for j in jobs
              if j.status == "live" and j.s0_pass and j.visa != "CLOSED" and j.id not in decided
              and (include_seen or not since or j.first_seen > since)]
    picked.sort(key=lambda j: (VISA_ORDER.get(j.visa, 3), -j.s1_score, j.id))
    return picked
