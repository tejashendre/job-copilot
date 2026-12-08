"""Apply queue: the jobs worth acting on, written for a chat assistant (ChatGPT, Claude) to read.

Reads data/site_jobs.jsonl and writes two files next to it:
  apply_queue.md         APPLY NOW, then REVIEW / CLARIFY jobs whose posting shows an open visa route
  apply_queue_review.md  REVIEW / CLARIFY jobs in a market where the owner has confirmed right to work
REVIEW jobs in a market where eligibility is unconfirmed are only counted: without a visa route they are
not jobs to apply for. Jobs the owner already applied to or skipped, or labelled "no", are left out.
The same rules as the shortlist page (shortlist/rules.py); no AI call, nothing sent. Drafts only.
"""

from __future__ import annotations

import json
from pathlib import Path

from jobcopilot.shortlist.build import _clean, read_jobs, responsibilities, rows, view
from jobcopilot.shortlist.rules import APPLY_NOW, REVIEW

QUEUE_NAME = "apply_queue.md"
REVIEW_NAME = "apply_queue_review.md"
JSON_NAME = "apply_queue.json"

TIER_APPLY = "apply"            # APPLY NOW
TIER_ROUTE = "review_route"     # REVIEW, visa route open in the posting
TIER_ELIGIBLE = "review_eligible"  # REVIEW, owner has the right to work in the market

# Words for the eligibility states of shortlist/rules.py. Who may work where comes from config/eligibility.yaml,
# which this file never copies: the assistant gets the state, not the owner's records.
ELIGIBILITY = {"eligible": "right to work confirmed by the owner for this market",
               "route_open": "the posting or the visa engine shows an open visa route",
               "unconfirmed": "not confirmed: no visa route found"}

GUIDE = """\
How to use this file (for the assistant reading it):
- These are drafts for the owner to send by hand. Never submit an application or send a message.
- Never state or imply a work-authorisation status. Where a job lists a question about the right to work,
  leave it for the owner to answer.
- Soft requirements (years, degree, preferred tools) never rule a job out; list them as gaps.
- Use only facts the owner gives you. Do not invent metrics, dates or employer facts.
- Score and class are rule-based inferences from the posting text, not facts about the employer.
"""


def hidden_ids(events_path: Path | None, labels_path: Path | None) -> set[str]:
    """Jobs the owner applied to or skipped (last decision), or labelled "no"."""
    from jobcopilot.site import store

    out: set[str] = set()
    if events_path and events_path.exists():
        out |= {jid for jid, d in store.latest_decisions(store.read_events(events_path)).items()
                if d in ("applied", "skipped")}
    if labels_path and labels_path.exists():
        out |= {jid for jid, row in store.read_labels(labels_path).items() if row.get("label") == "no"}
    return out


def tier_of(a) -> str:
    if a.klass == APPLY_NOW:
        return TIER_APPLY
    if a.klass == REVIEW and a.eligibility == "route_open":
        return TIER_ROUTE
    if a.klass == REVIEW and a.eligibility == "eligible":
        return TIER_ELIGIBLE
    return ""


def build(jobs: list[dict], hidden: set[str] | None = None) -> dict:
    v = view(jobs, market="all")
    shown = rows(v["assessed"], v["rules"], hidden=frozenset(hidden or ()))
    items, skipped_unconfirmed = [], 0
    for j, a, extra in shown:
        t = tier_of(a)
        if not t:
            skipped_unconfirmed += a.klass == REVIEW
            continue
        items.append({
            "tier": t, "id": j.get("id", ""), "company": _clean(j.get("company")), "title": _clean(j.get("title")),
            "place": _clean(j.get("country")), "location": _clean(j.get("location_raw")),
            "other_locations": extra, "class": a.klass, "level": a.level or "unstated",
            "visa": (j.get("visa") or "").upper(), "visa_reason": _clean(j.get("visa_reason")),
            "score": round(a.desired_score, 2), "why": [_clean(r) for r in a.reasons],
            "questions": [_clean(q) for q in a.questions], "gaps": [_clean(g) for g in a.gaps],
            "eligibility": a.eligibility, "duties": responsibilities(j.get("description") or ""),
            "posted": (j.get("posted_at") or j.get("first_seen") or "")[:10], "url": j.get("url", ""),
        })
    counts = {t: sum(i["tier"] == t for i in items) for t in (TIER_APPLY, TIER_ROUTE, TIER_ELIGIBLE)}
    return {"items": items, "counts": counts, "review_unconfirmed": skipped_unconfirmed,
            "published": len(jobs), "hidden": len(hidden or ())}


def _block(n: int, i: dict) -> list[str]:
    where = i["place"] + (f" ({i['location']})" if i["location"] and i["location"] != i["place"] else "")
    if i["other_locations"]:
        where += f", plus {i['other_locations']} more location(s)"
    out = [f"### {n}. {i['title']} - {i['company']}",
           f"- Job id: `{i['id']}`",
           f"- Where: {where}",
           f"- Class: {i['class']} | level: {i['level']} | desired-work score: {i['score']}",
           f"- Eligibility: {ELIGIBILITY.get(i['eligibility'], i['eligibility'])}",
           f"- Visa engine: {i['visa'] or 'unknown'}" + (f" ({i['visa_reason']})" if i["visa_reason"] else ""),
           f"- Posted: {i['posted'] or 'unknown'}",
           f"- Apply link: {i['url']}"]
    if i["duties"]:
        out.append("- What the role does: " + " / ".join(i["duties"]))
    if i["why"]:
        out.append("- Why it is here: " + "; ".join(i["why"]))
    if i["questions"]:
        out.append("- Clarify first: " + "; ".join(i["questions"]))
    if i["gaps"]:
        out.append("- Gaps (soft, never blocking): " + "; ".join(i["gaps"]))
    return out + [""]


def render(q: dict, today: str = "") -> tuple[str, str]:
    c = q["counts"]
    head = [f"Run date: {today or 'not given'}. Published jobs read: {q['published']}; "
            f"already applied, skipped or labelled no: {q['hidden']} (left out).", ""]
    main = ["# Apply queue", ""] + head + [GUIDE,
            f"APPLY NOW: {c[TIER_APPLY]}. Review with an open visa route: {c[TIER_ROUTE]}. "
            f"Review in a market where you can already work: {c[TIER_ELIGIBLE]} (in {REVIEW_NAME}). "
            f"Review with no visa route found: {q['review_unconfirmed']} (not listed).", ""]
    sections = ((TIER_APPLY, "## APPLY NOW"), (TIER_ROUTE, "## Review first: the posting shows an open visa route"))
    for tier, title in sections:
        main += [title, ""]
        picked = [i for i in q["items"] if i["tier"] == tier]
        if not picked:
            main += ["None today.", ""]
        for n, i in enumerate(picked, 1):
            main += _block(n, i)
    review = ["# Apply queue: review list (markets where you can already work)", ""] + head + [GUIDE]
    picked = [i for i in q["items"] if i["tier"] == TIER_ELIGIBLE]
    if not picked:
        review += ["None today.", ""]
    for n, i in enumerate(picked, 1):
        review += _block(n, i)
    return _clean_text("\n".join(main)), _clean_text("\n".join(review))


def _clean_text(text: str) -> str:
    return text.replace("\u2014", "-").rstrip() + "\n"


def write(data_dir: Path, *, today: str = "", events: Path | None = None, labels: Path | None = None) -> dict:
    q = build(read_jobs(data_dir / "site_jobs.jsonl"), hidden_ids(events, labels))
    main, review = render(q, today)
    (data_dir / QUEUE_NAME).write_text(main, encoding="utf-8")
    (data_dir / REVIEW_NAME).write_text(review, encoding="utf-8")
    (data_dir / JSON_NAME).write_text(json.dumps({k: v for k, v in q.items()}, ensure_ascii=False, indent=1)
                                      .replace("\u2014", "-") + "\n", encoding="utf-8")
    return q
