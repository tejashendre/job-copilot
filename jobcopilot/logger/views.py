"""The four logger views (ARCHITECTURE section 9). Input: Event and Job objects; output: plain dicts.

No title or keyword lists live here. What counts as "have" (skills, languages) is passed in by the
caller, and a role family is the job's department or its normalised title until S2/ESCO maps exist.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Callable, Iterable

from jobcopilot.models import Event, Job, Visa

# Furthest stage first: a job counts at the furthest stage any of its events reached.
STAGES = ["offer", "interview", "replied", "contacted", "applied", "saved", "skipped", "shown", "seen"]
_OUTCOME_ORDER = ["offer", "interview", "replied"]


def load_events(path: str | Path) -> list[Event]:
    """Read events.jsonl; a missing file is an empty log, a malformed line is skipped."""
    p = Path(path)
    if not p.exists():
        return []
    out: list[Event] = []
    for line in p.read_text(encoding="utf-8").split("\n"):  # not splitlines(): it also splits on U+2028 inside JSON strings
        if not line.strip():
            continue
        try:
            d = json.loads(line)
            out.append(Event(ts=d["ts"], type=d["type"], job_id=d.get("job_id", ""), payload=d.get("payload") or {}))
        except (ValueError, KeyError, TypeError):
            continue
    return out


def pipeline(events: Iterable[Event]) -> dict:
    """Jobs per furthest stage, plus rejections by stage. `rejected` is an outcome, not a stage."""
    furthest: dict[str, str] = {}
    rejected: dict[str, dict] = {}
    for e in events:
        if not e.job_id:
            continue
        if e.type == "rejected":
            rejected[e.job_id] = e.payload
            continue
        if e.type in STAGES:
            cur = furthest.get(e.job_id)
            if cur is None or STAGES.index(e.type) < STAGES.index(cur):
                furthest[e.job_id] = e.type
    counts = Counter(furthest.values())
    return {
        "stages": {s: counts.get(s, 0) for s in STAGES},
        "rejected": len(rejected),
        "rejected_by_stage": dict(Counter(p.get("stage", "unknown") for p in rejected.values())),
        "jobs": len(furthest.keys() | rejected.keys()),
    }


def gaps(jobs: Iterable[Job], events: Iterable[Event] = (), *, top: int = 50,
         have_skills: Iterable[str] = (), have_languages: Iterable[str] = ()) -> dict:
    """Recurring requirements across the best matches (the learning list).

    Best matches = the `top` S0-passing jobs by S1 score. Skills and languages the caller says it
    already has are left out. Years asked is reported as a distribution only: it never blocks a job.
    `gap_found` events (payload {"gap": text}) are counted alongside.
    """
    best = sorted((j for j in jobs if j.s0_pass), key=lambda j: j.s1_score, reverse=True)[:top]
    have_s = {s.lower() for s in have_skills}
    have_l = {s.lower() for s in have_languages}
    skills: Counter = Counter()
    langs: Counter = Counter()
    years: Counter = Counter()
    for j in best:
        skills.update({s for s in j.skills if s.lower() not in have_s})
        langs.update({x for x in j.languages_required if x.split(":")[0].lower() not in have_l})
        if j.years_asked is not None:
            years[j.years_asked] += 1
    logged = Counter(e.payload.get("gap", "") for e in events if e.type == "gap_found" and e.payload.get("gap"))
    return {
        "best_matches": len(best),
        "missing_skills": skills.most_common(),
        "missing_languages": langs.most_common(),
        "years_asked": sorted(years.items()),
        "logged_gaps": logged.most_common(),
    }


def what_works(events: Iterable[Event], jobs: Iterable[Job] = (), *, min_repeat: int = 3) -> dict:
    """Reply/interview/offer rate per country, channel and angle among applied or contacted jobs.

    Channel and angle come from the applied/contacted event payload; country from the payload, else
    the job. Repeated skip reasons are listed as proposals only (min_repeat or more): adopting a rule
    needs the owner's approval.
    """
    events = list(events)
    country_of = {j.id: j.country for j in jobs}
    attempts: dict[str, dict] = {}
    for e in events:
        if e.type in ("applied", "contacted") and e.job_id and e.job_id not in attempts:
            attempts[e.job_id] = {
                "country": e.payload.get("country") or country_of.get(e.job_id, ""),
                "channel": e.payload.get("channel", ""),
                "angle": e.payload.get("angle", ""),
            }
    replied = {e.job_id for e in events if e.type in _OUTCOME_ORDER}
    interviews = {e.job_id for e in events if e.type in ("interview", "offer")}
    out: dict = {"attempts": len(attempts)}
    for dim in ("country", "channel", "angle"):
        rows: dict[str, dict] = defaultdict(lambda: {"n": 0, "replied": 0, "interview": 0})
        for jid, a in attempts.items():
            r = rows[a[dim] or "unknown"]
            r["n"] += 1
            r["replied"] += jid in replied
            r["interview"] += jid in interviews
        out[dim] = {k: {**v, "reply_rate": round(v["replied"] / v["n"], 3)} for k, v in sorted(rows.items())}
    reasons = Counter(e.payload.get("reason", "") for e in events if e.type == "skipped" and e.payload.get("reason"))
    out["proposed_rules"] = [(r, n) for r, n in reasons.most_common() if n >= min_repeat]
    return out


def _title_family(job: Job) -> str:
    base = job.department or job.title
    return re.sub(r"[\d()\[\]/,-]+", " ", base.lower()).split("  ")[0].strip() or "unknown"


def _week(job: Job) -> str:
    try:
        d = date.fromisoformat((job.first_seen or "")[:10])
    except ValueError:
        return ""
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def market_fit_map(jobs: Iterable[Job], *, strong_score: float | None = None,
                   family_of: Callable[[Job], str] = _title_family) -> dict:
    """Weekly count of strong fits per role family x visa verdict, with week-on-week movement.

    Strong = passed S0 and scored at least `strong_score`; default is the 75th percentile of the S0
    passers' scores (computed, not a fixed threshold). `family_of` is where ESCO occupations plug in.
    Jobs without a first_seen date are left out of the weekly table.
    """
    passers = [j for j in jobs if j.s0_pass]
    if strong_score is None:
        scores = sorted(j.s1_score for j in passers)
        strong_score = scores[int(len(scores) * 0.75)] if scores else 0.0
    cells: dict[str, dict[str, Counter]] = defaultdict(lambda: defaultdict(Counter))
    for j in passers:
        wk = _week(j)
        if wk and j.s1_score >= strong_score:
            cells[wk][family_of(j)][j.visa or "unknown"] += 1
    weeks = sorted(cells)
    table = {}
    prev: Counter = Counter()
    for wk in weeks:
        cur = Counter({f: sum(v.values()) for f, v in cells[wk].items()})
        table[wk] = {
            "families": {f: dict(v) for f, v in sorted(cells[wk].items())},
            "open_first": sorted(cells[wk], key=lambda f: (-cells[wk][f][Visa.OPEN.value], -cur[f])),
            "change": {f: cur[f] - prev.get(f, 0) for f in cur},
        }
        prev = cur
    return {"strong_score": strong_score, "weeks": table}
