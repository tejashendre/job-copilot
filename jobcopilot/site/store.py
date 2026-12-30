"""Flat-file access for the website. The site alone writes events.jsonl; it only reads job files:
site_jobs.jsonl (the published slim file) when present, else jobs_live.jsonl (a local full run)."""

from __future__ import annotations

import csv
import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from jobcopilot import config
from jobcopilot.models import Event, Job, role_key

DECISIONS = {"applied": "applied", "saved": "saved", "skipped": "skipped"}
VISA_ORDER = {"OPEN": 0, "CHECK": 1, "CLOSED": 2, "": 3}
PAGE_SIZE = 50


def events_path() -> Path:
    return Path(os.environ.get("JOBCOPILOT_EVENTS_PATH", "events.jsonl"))


def contacts_path() -> Path:
    """The owner's own contacts export (warm-path finder). Next to events.jsonl: on the server that is the
    state folder, which is backed up there and never copied to GitHub or sent to an AI provider."""
    return Path(os.environ.get("JOBCOPILOT_CONTACTS_PATH", str(events_path().parent / "contacts.csv")))


def contacts_by_company() -> dict:
    """Contacts by company key, parsed once until the file changes; {} when there is no file."""
    from jobcopilot.reach import paths

    return _cached(contacts_path(), lambda p: paths.index(paths.load_contacts(p))) or {}


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# Parsed files, kept until the file changes (path -> (modified time, size, parsed)). Every page used to read
# and parse the 16 MB site file again: about 0.4 s a page on 5,799 jobs (16 Nov 2026). Callers get the same
# Job objects each time and must not change them; lists and dicts handed out are copies.
_parsed: dict[str, tuple[int, int, object]] = {}


def _cached(path: Path, parse):
    try:
        st = path.stat()
    except OSError:
        _parsed.pop(str(path), None)
        return None
    hit = _parsed.get(str(path))
    if hit is None or hit[:2] != (st.st_mtime_ns, st.st_size):
        hit = (st.st_mtime_ns, st.st_size, parse(path))
        _parsed[str(path)] = hit
    return hit[2]


def jobs_file(data_dir: Path | None = None) -> Path:
    folder = data_dir or config.DATA_DIR
    path = folder / "site_jobs.jsonl"
    return path if path.exists() else folder / "jobs_live.jsonl"


def _parse_jobs(path: Path) -> list[Job]:
    jobs = []
    for line in path.read_text(encoding="utf-8").split("\n"):  # not splitlines(): it also splits on U+2028 inside JSON strings
        if line.strip():
            jobs.append(Job.from_dict(json.loads(line)))
    return jobs


def load_jobs(data_dir: Path | None = None) -> list[Job]:
    return list(_cached(jobs_file(data_dir), _parse_jobs) or [])


def load_sidecar(name: str, data_dir: Path | None = None) -> dict[str, dict]:
    """Rows by job id from a collector sidecar file (s2.jsonl, dossiers.jsonl); {} when it is not there."""
    return {row["id"]: row for row in read_events((data_dir or config.DATA_DIR) / name) if isinstance(row, dict) and row.get("id")}


def read_events(path: Path) -> list[dict]:
    return list(_cached(path, _parse_events) or [])


def _parse_events(path: Path) -> list[dict]:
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


def hidden_jobs(jobs: list[dict], events: list[dict], labels: dict[str, dict]) -> set[str]:
    """Ids the shortlist, the apply queue and the digest leave out: every job applied to, skipped or labelled "no",
    and the same role under another id. A role applied to is gone everywhere, as on the first page (today_page),
    also when the posting it was made on has closed: the event keeps its title and employer. A role refused is
    gone in that country only, because the reason may have been the place."""
    decided = latest_decisions(events)
    out = {jid for jid, d in decided.items() if d in ("applied", "skipped")}
    refused = {jid for jid, d in decided.items() if d == "skipped"}
    refused |= {jid for jid, row in labels.items() if row.get("label") == "no"}
    out |= refused
    applied_roles = {role_key((e.get("payload") or {}).get("company") or "", (e.get("payload") or {}).get("title") or "")
                     for e in events if e.get("type") == "applied" and decided.get(e.get("job_id")) == "applied"}
    refused_roles = set()
    keys = {}
    for j in jobs:
        key = keys[j.get("id")] = role_key(j.get("company") or "", j.get("title") or "")
        if decided.get(j.get("id")) == "applied":
            applied_roles.add(key)
        elif j.get("id") in refused:
            refused_roles.add((key, j.get("country") or ""))
    applied_roles = {k for k in applied_roles if all(k)}   # an old event without a title names no role
    kept = {jid for jid, d in decided.items() if d == "saved"}
    out |= {j["id"] for j in jobs if j.get("id") and j["id"] not in kept
            and (keys[j["id"]] in applied_roles or (keys[j["id"]], j.get("country") or "") in refused_roles)}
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


@dataclass
class Group:
    """The same title at the same company, possibly in several places: one row on the page."""
    job: Job                   # the best-ranked member, shown and acted on
    locations: list[str]       # distinct places across all members, best member first

    @property
    def count(self) -> int:
        return len(self.locations)


def _place(job: Job) -> str:
    return job.location_raw or job.country or "location unknown"


def group_jobs(jobs: list[Job]) -> list[Group]:
    """Group ranked jobs by (company, title), keeping the rank of each group's first member."""
    groups: dict[tuple[str, str], Group] = {}
    for j in jobs:
        key = (" ".join(j.company.lower().split()), " ".join(j.title.lower().split()))
        g = groups.get(key)
        if g is None:
            groups[key] = Group(job=j, locations=[_place(j)])
        elif _place(j) not in g.locations:
            g.locations.append(_place(j))
    return list(groups.values())


def today_page(jobs: list[Job], events: list[dict], *, include_seen: bool = False, country: str = "",
               visa: str = "", remote: str = "", page: int = 1, hidden: frozenset[str] | set[str] = frozenset(),
               segment_of: dict[str, str] | None = None, segment: str = "") -> dict:
    """One page of grouped rows, plus the option lists for the filters.

    A group is hidden once any of its members has a decision, so applying to one city does not
    bring the same role back from another city. Filters apply before grouping. `hidden` job ids
    (labelled "no") are left out of the new-jobs view; `include_seen` still shows them.
    """
    since = last_visit(events)
    decided = latest_decisions(events)
    eligible = [j for j in jobs if j.status == "live" and j.s0_pass and j.visa != "CLOSED"]
    eligible.sort(key=lambda j: (VISA_ORDER.get(j.visa, 3), -j.s1_score, j.id))
    done = {(" ".join(j.company.lower().split()), " ".join(j.title.lower().split()))
            for j in eligible if j.id in decided}
    new = [j for j in eligible if include_seen or ((not since or j.first_seen > since) and j.id not in hidden)]
    options = {"countries": sorted({j.country for j in new if j.country}),
               "remotes": sorted({j.remote for j in new if j.remote})}
    # `segment_of` (job id -> segment name, from the shortlist's assessment) sorts the list into kinds of
    # relevance; a job it does not know is "outside". The counts are of this view before the other filters.
    seg = (lambda j: segment_of.get(j.id, "outside")) if segment_of is not None else (lambda j: "")
    segments: dict[str, int] = {}
    for j in new:
        segments[seg(j)] = segments.get(seg(j), 0) + 1
    picked = [j for j in new
              if (not country or j.country == country)
              and (not visa or (j.visa or "unknown") == visa)
              and (not remote or j.remote == remote)
              and (not segment or seg(j) == segment)]
    rows = [g for g in group_jobs(picked)
            if (" ".join(g.job.company.lower().split()), " ".join(g.job.title.lower().split())) not in done]
    pages = max(1, -(-len(rows) // PAGE_SIZE))
    page = min(max(page, 1), pages)
    return {"rows": rows[(page - 1) * PAGE_SIZE: page * PAGE_SIZE], "total": len(rows),
            "page": page, "pages": pages, "segments": segments, "jobs_in_view": len(new), **options}


# ---------------------------------------------------------------- evaluation labels (phase 3, slice 3.2)

LABELS = ("apply", "maybe", "no")
LABEL_COLUMNS = ["job_url", "label", "reason", "title", "company", "job_id", "labelled_at", "tags"]


def labels_path() -> Path:
    return Path(os.environ.get("JOBCOPILOT_LABELS_PATH", str(config.CONFIG_DIR / "eval_labels.csv")))


def read_labels(path: Path) -> dict[str, dict]:
    """Latest label per job id (a later row replaces an earlier one). Rows without a job_id
    (hand-written, or the old header comment) are skipped."""
    return dict(_cached(path, _parse_labels) or {})


def _parse_labels(path: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    with path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            jid = (row.get("job_id") or "").strip()
            if jid and (row.get("label") or "") in LABELS:
                out[jid] = row
    return out


def append_label(path: Path, job: Job, label: str, reason: str, tags: list[str] | None = None) -> None:
    """Append one row; the file keeps every label ever given, read_labels keeps the latest."""
    if label not in LABELS:
        raise ValueError(f"label must be one of {LABELS}")
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    if path.exists():   # upgrade the old 3-column file (job_url,label,reason) in place, once
        with path.open(newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            if reader.fieldnames != LABEL_COLUMNS:
                rows = [r for r in reader if (r.get("job_url") or "").strip() and not r["job_url"].startswith("#")]
                with path.open("w", newline="", encoding="utf-8") as out:
                    w = csv.DictWriter(out, fieldnames=LABEL_COLUMNS, extrasaction="ignore", lineterminator="\n")
                    w.writeheader()
                    w.writerows(rows)
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=LABEL_COLUMNS, lineterminator="\n")
        if new:
            w.writeheader()
        w.writerow({"job_url": job.url, "label": label, "reason": reason.strip(), "title": job.title,
                    "company": job.company, "job_id": job.id, "labelled_at": now_iso(),
                    "tags": ",".join(tags or [])})
