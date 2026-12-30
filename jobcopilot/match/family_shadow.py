"""Shadow report for the primary job families (slice F.1, ARCHITECTURE M17). Reads the data files, writes
data/families_shadow.json and data/families_shadow.md, and changes nothing else: no job is dropped,
published, hidden or reordered by it.

Measured against today's behaviour (the shortlist classes of shortlist/rules.py):
  recoverable   a job with a primary family that the shortlist does not show today (SKIP, or REVIEW under
                the review line): what a family-aware view could add.
  at risk       a job the shortlist shows today that the family rules put in OUT or NONE: what a family gate
                would lose. Any later slice that filters by family must keep this at zero.
  wrong APPLY   an APPLY NOW job the family rules exclude (for example an engineering-manager role).
With data/jobs_live.jsonl present (the VPS), it also counts S0-dropped records by family from the title
alone, so the jobs pruned before any classification can be seen.
"""

from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

from jobcopilot import config
from jobcopilot.collect.publish import SITE_FILE
from jobcopilot.match import families as fam
from jobcopilot.shortlist import build as sb
from jobcopilot.shortlist.rules import APPLY_NOW, REVIEW, SKIP

FAMILY_CODES = tuple(f"F{i}" for i in range(1, 10))
SAMPLES = 8          # example jobs kept per bucket in the report
LABEL_FIELDS = ["job_id", "title", "company", "market", "proposed_family", "proposed_reason", "reviewed_family", "notes"]


def market_of(job: dict, prefs: dict) -> str:
    europe = set(prefs["markets"]["europe"])
    english = {str(c).upper() for c in prefs["markets"].get("english_speaking") or []}
    region = sb.region_pattern((prefs.get("remote") or {}).get("accept_region_terms") or [])
    if sb.india_place(job, sb.india_markets(prefs)):
        return "india"
    place = sb.europe_place(sb.job_country(job), job.get("location_raw") or "", job.get("remote") or "", europe, region)
    if place:
        return "europe" if place != sb.REMOTE else "remote"
    return "english" if sb.job_country(job) in english else "other"


def _read(path: Path):
    if not path.exists():
        return
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)


def read_reviews(path: Path) -> dict[str, str]:
    """{job_id: reviewed_family} for rows a human filled in."""
    if not path.exists():
        return {}
    with open(path, encoding="utf-8", newline="") as fh:
        return {r["job_id"]: r["reviewed_family"].strip().upper() for r in csv.DictReader(fh)
                if r.get("job_id") and (r.get("reviewed_family") or "").strip()}


def accuracy(reviews: dict[str, str], predicted: dict[str, str]) -> dict:
    scored = [(reviews[j], predicted[j]) for j in reviews if j in predicted]
    agree = sum(1 for a, b in scored if a == b)
    return {"reviewed": len(reviews), "scored": len(scored), "agree": agree,
            "accuracy": round(agree / len(scored), 3) if scored else None,
            "note": "" if scored else "not measured: no reviewed rows in config/family_labels.csv yet",
            "confusion": dict(Counter(f"{a} -> {b}" for a, b in scored if a != b))}


def run(data_dir: Path, *, labels_path: Path | None = None) -> dict:
    prefs = config.preferences()
    jobs = list(_read(data_dir / SITE_FILE))
    view = sb.view(jobs, market="every")
    rules = view["rules"]
    current = {j["id"]: a for j, a in view["assessed"]}
    coverage: dict[str, Counter] = defaultdict(Counter)
    levels: dict[str, Counter] = defaultdict(Counter)
    ai: dict[str, Counter] = defaultdict(Counter)
    buckets: dict[str, list] = defaultdict(list)
    counts: Counter = Counter()
    predicted: dict[str, str] = {}
    label_rows: list[dict] = []
    per_bucket: Counter = Counter()
    for j in jobs:
        f = fam.classify(j.get("title") or "", j.get("description") or "", seniority=j.get("seniority") or "",
                         years=j.get("years_asked"))
        market = market_of(j, prefs)
        predicted[j["id"]] = f.primary
        coverage[f.primary][market] += 1
        levels[f.primary][f.level] += 1
        ai[f.primary]["ai_named" if f.ai_intensity else "no_ai"] += 1
        a = current.get(j["id"])
        shown = bool(a) and (a.klass == APPLY_NOW or (a.klass == REVIEW and a.desired_score >= rules.review_min))
        sample = {"id": j["id"], "title": j.get("title"), "company": j.get("company"), "market": market,
                  "family": f.primary, "reason": f.reason, "level": f.level,
                  "current": a.klass if a else "not in a view", "current_score": round(a.desired_score, 2) if a else None}
        if f.primary in FAMILY_CODES and a and not shown:
            counts["recoverable"] += 1
            counts[f"recoverable_{f.primary}"] += 1
            counts[f"recoverable_{market}"] += 1
            if f.level == "early-career":
                counts["recoverable_early_career"] += 1
            if a.klass == SKIP:
                counts["recoverable_from_skip"] += 1
            if len(buckets["recoverable"]) < 40:
                buckets["recoverable"].append(sample)
        if shown and f.primary in (fam.OUT, fam.NONE):
            counts["at_risk"] += 1
            buckets["at_risk"].append(sample)
        if a and a.klass == APPLY_NOW and f.primary == fam.OUT:
            counts["wrong_apply_now"] += 1
            buckets["wrong_apply_now"].append(sample)
        if shown:
            counts["shown_today"] += 1
            if f.primary in FAMILY_CODES:
                counts["shown_today_with_family"] += 1
        if per_bucket[f.primary] < SAMPLES:
            per_bucket[f.primary] += 1
            buckets[f"sample_{f.primary}"].append(sample)
            label_rows.append({"job_id": j["id"], "title": j.get("title") or "", "company": j.get("company") or "",
                               "market": market, "proposed_family": f.primary, "proposed_reason": f.reason,
                               "reviewed_family": "", "notes": ""})
    dropped = _dropped_by_family(data_dir / "jobs_live.jsonl")
    reviews = read_reviews(labels_path or (config.CONFIG_DIR / "family_labels.csv"))
    report = {
        "published_jobs": len(jobs),
        "coverage": {k: dict(v) for k, v in sorted(coverage.items())},
        "levels": {k: dict(v) for k, v in sorted(levels.items())},
        "ai_intensity": {k: dict(v) for k, v in sorted(ai.items())},
        "counts": dict(counts),
        "accuracy": accuracy(reviews, predicted),
        "dropped_before_classification": dropped,
        "examples": {k: v for k, v in buckets.items()},
    }
    (data_dir / "families_shadow.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    (data_dir / "families_shadow.md").write_text(render(report), encoding="utf-8")
    with open(data_dir / "family_review_sample.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=LABEL_FIELDS)
        w.writeheader()
        w.writerows(label_rows)
    return report


def _dropped_by_family(path: Path) -> dict:
    """S0-dropped records in the working file, by drop reason and family from the title alone (the minimal
    record keeps no description). {} without the file (cloud sessions read only the published file)."""
    if not path.exists():
        return {}
    out: dict[str, Counter] = defaultdict(Counter)
    for j in _read(path):
        if j.get("s0_pass") or j.get("status") != "live":
            continue
        reason = (j.get("s0_reason") or "").split(":", 1)[0] or "unknown"
        out[reason][fam.classify(j.get("title") or "", seniority=j.get("seniority") or "").primary] += 1
    return {k: dict(v) for k, v in sorted(out.items())}


def render(report: dict) -> str:
    names = {c: f["name"] for c, f in fam.rules().families.items()}
    markets = ["india", "europe", "remote", "english", "other"]
    lines = ["# Job families: shadow report", "",
             f"Published jobs read: {report['published_jobs']}. Shadow mode: nothing was dropped, published or hidden.", "",
             "## Coverage by family and market", "",
             "| Family | " + " | ".join(markets) + " | total | early-career | unstated level | senior |",
             "|---|" + "---|" * (len(markets) + 4)]
    for code in [*FAMILY_CODES, fam.REVIEW, fam.NONE, fam.OUT]:
        row = report["coverage"].get(code, {})
        lv = report["levels"].get(code, {})
        label = f"{code} {names.get(code, '')}".strip()
        lines.append(f"| {label} | " + " | ".join(str(row.get(m, 0)) for m in markets)
                     + f" | {sum(row.values())} | {lv.get('early-career', 0)} | {lv.get('unstated', 0)} | {lv.get('senior', 0)} |")
    c = report["counts"]
    acc = report["accuracy"]
    lines += ["", "## Against today's shortlist", "",
              f"- Shown today: {c.get('shown_today', 0)}, of which {c.get('shown_today_with_family', 0)} have a primary family.",
              f"- Recoverable (a family, not shown today): {c.get('recoverable', 0)}; from SKIP {c.get('recoverable_from_skip', 0)};"
              f" early-career {c.get('recoverable_early_career', 0)}; India {c.get('recoverable_india', 0)}; Europe {c.get('recoverable_europe', 0)}.",
              "  By family: " + ", ".join(f"{k} {c.get('recoverable_' + k, 0)}" for k in FAMILY_CODES) + ".",
              f"- Not covered by a family (shown today, OUT or NONE here): {c.get('at_risk', 0)}. A view built on families"
              " alone would lose these, so family views are added beside the desired-work views, never in front of them.",
              f"- APPLY NOW today that the family rules exclude: {c.get('wrong_apply_now', 0)}.",
              f"- Accuracy on reviewed examples: {acc['accuracy'] if acc['accuracy'] is not None else acc['note']}"
              + (f" ({acc['agree']} of {acc['scored']})" if acc["scored"] else ""), ""]
    if report["dropped_before_classification"]:
        lines += ["## Dropped in S0 before classification (title only)", ""]
        for reason, row in report["dropped_before_classification"].items():
            lines.append(f"- {reason}: " + ", ".join(f"{k} {v}" for k, v in sorted(row.items())))
        lines.append("")
    for key, title in (("wrong_apply_now", "APPLY NOW today, excluded here"), ("at_risk", "Shown today, not covered by a family"),
                       ("recoverable", "Recoverable, first 40")):
        rows = report["examples"].get(key) or []
        if rows:
            lines += [f"## {title}", ""]
            lines += [f"- {r['family']} | {r['title']} at {r['company']} ({r['market']}; today {r['current']}"
                      f" {r['current_score']}) | {r['reason']}" for r in rows]
            lines.append("")
    return "\n".join(lines) + "\n"
