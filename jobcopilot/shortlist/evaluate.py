"""Shortlist against the owner's labels (config/eval_labels.csv, latest label per job).

apply and maybe count as relevant, no as not relevant. "Shown" means the shortlist would list the job
(APPLY NOW, or REVIEW / CLARIFY at or above the review line). Every figure comes with its sample size:
with few labels these are counts, not rates to rely on. Nothing here is a probability of being hired.
"""

from __future__ import annotations

import json
from pathlib import Path

from jobcopilot.shortlist import build as sb
from jobcopilot.shortlist.rules import APPLY_NOW, REVIEW, SKIP

RELEVANT = ("apply", "maybe")
VISA_TAG = "location_visa"


def labelled_jobs(data_dir: Path, ids: set[str]) -> list[dict]:
    """The labelled jobs still in data/: the full working file when it is there, else the published file."""
    path = data_dir / "jobs_live.jsonl"
    if not path.exists():
        path = data_dir / "site_jobs.jsonl"
    if not path.exists() or not ids:
        return []
    out = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if any(i in line for i in ids):   # cheap check before parsing: the working file is large
                job = json.loads(line)
                if job.get("id") in ids and job.get("s0_pass", True):
                    out.append(job)
    return out


def evaluate(jobs: list[dict], labels: dict[str, dict]) -> dict:
    view = sb.view(jobs)
    rules = view["rules"]
    shown_ids = {j["id"] for j, _, _ in sb.rows(view["assessed"], rules)}
    rows = []
    for j, a in view["assessed"]:
        row = labels.get(j["id"])
        if row:
            rows.append({"id": j["id"], "title": j.get("title", ""), "company": j.get("company", ""),
                         "label": row["label"], "tags": [t for t in (row.get("tags") or "").split(",") if t],
                         "klass": a.klass, "score": a.desired_score, "shown": j["id"] in shown_ids})
    relevant = [r for r in rows if r["label"] in RELEVANT]
    shown = [r for r in rows if r["shown"]]
    top10 = sorted(shown, key=lambda r: -r["score"])[:10]
    return {
        "labels": len(labels), "in_view": len(rows), "not_in_view": len(labels) - len(rows),
        "relevant": len(relevant), "shown": len(shown),
        "shown_relevant": sum(r["label"] in RELEVANT for r in shown),
        "top10": len(top10), "top10_relevant": sum(r["label"] in RELEVANT for r in top10),
        # a job the owner refused for location or visa that the rules call APPLY NOW, or one he would apply to
        # that the rules skip for a visa reason: both are eligibility errors
        "eligibility_errors": [r for r in rows if (r["klass"] == APPLY_NOW and VISA_TAG in r["tags"] and r["label"] == "no")],
        "missed": [r for r in relevant if not r["shown"]],
        "wrongly_shown": [r for r in shown if r["label"] == "no"],
        "rows": rows,
    }


def report(result: dict) -> str:
    r = result
    lines = [f"labels: {r['labels']} jobs labelled; {r['in_view']} of them are in the Europe view now "
             f"({r['not_in_view']} closed, outside Europe or dropped by S0)"]
    if not r["in_view"]:
        return lines[0] + "\nno labelled job to compare: label jobs on the site's /label page first"
    lines.append(f"precision of shown jobs: {r['shown_relevant']} relevant of {r['shown']} shown and labelled")
    lines.append(f"recall of relevant jobs: {r['shown_relevant']} shown of {r['relevant']} labelled apply or maybe")
    lines.append(f"top 10 by score: {r['top10_relevant']} relevant of {r['top10']} labelled (Precision@10 needs 10 labelled)")
    lines.append(f"eligibility errors: {len(r['eligibility_errors'])}")
    for name, key in (("relevant but not shown", "missed"), ("shown but labelled no", "wrongly_shown")):
        for row in r[key]:
            lines.append(f"  {name}: {row['title']} at {row['company']} ({row['klass']}, score {row['score']:.2f})")
    if r["in_view"] < 30:
        lines.append(f"only {r['in_view']} labelled jobs in view: these are counts, not accuracy. 30 or more are needed.")
    return "\n".join(lines).replace("\u2014", "-")


def run(data_dir: Path, labels: dict[str, dict]) -> str:
    return report(evaluate(labelled_jobs(data_dir, set(labels)), labels))
