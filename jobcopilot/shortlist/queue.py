"""Apply queue: the jobs worth acting on, written for a chat assistant (ChatGPT, Claude) to read.

Reads data/site_jobs.jsonl and writes, next to it:
  apply_queue.md         1. the best `top` jobs outside India, by profile fit; 2. India APPLY NOW
  apply_queue_abroad.md  every APPLY NOW and REVIEW job outside India, in the same order
  apply_queue_review.md  REVIEW jobs in India (a market where the owner has confirmed right to work)
  apply_queue.json       every listed job with its fields
Outside India the owner applies everywhere the profile fits, so a REVIEW job with no visa route in the
posting is listed too, marked "sponsorship to ask"; one whose posting rules sponsorship out (the visa engine's
quote matches a negative signal) is marked so and goes last. Otherwise early-career before unstated before
senior, then the desired-work score; a visa route the posting shows breaks a tie. Classes come from the same rules as the shortlist page (shortlist/rules.py) and are
not changed here: no job becomes APPLY NOW on an assumption. TECHNICAL STRETCH and SKIP are not listed.
Jobs the owner applied to or skipped, or labelled "no", are left out. No AI call, nothing sent. Drafts only.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from jobcopilot import config
from jobcopilot.visa.signals import SignalMatcher

from jobcopilot.shortlist.build import _clean, india_markets, read_jobs, responsibilities, rows, view
from jobcopilot.shortlist.rules import APPLY_NOW, LEVEL_ORDER, REVIEW, country_name, fit, work_answer

QUEUE_NAME = "apply_queue.md"
ABROAD_NAME = "apply_queue_abroad.md"
REVIEW_NAME = "apply_queue_review.md"
JSON_NAME = "apply_queue.json"
TOP_ABROAD = 150   # rows in section 1 of apply_queue.md; the full list is in apply_queue_abroad.md

TIER_APPLY = "apply"               # APPLY NOW
TIER_ROUTE = "review_route"        # REVIEW, visa route open in the posting
TIER_ELIGIBLE = "review_eligible"  # REVIEW, owner has the right to work in the market
TIER_SPONSOR = "review_sponsor"    # REVIEW, no visa route shown: sponsorship is a question for the employer
TIERS = (TIER_APPLY, TIER_ROUTE, TIER_ELIGIBLE, TIER_SPONSOR)

# Words for the eligibility states of shortlist/rules.py. Who may work where comes from config/eligibility.yaml,
# which this file never copies: the assistant gets the state, not the owner's records.
ELIGIBILITY = {"eligible": "right to work confirmed by the owner for this market",
               "route_open": "the posting or the visa engine shows an open visa route",
               "unconfirmed": "sponsorship to ask: the posting shows no visa route; ask the employer",
               "refused": "the posting rules out sponsorship or asks for existing work authorisation (see the "
                          "visa engine quote); apply only if that does not exclude you"}

GUIDE = """\
How to use this file (for the assistant reading it):
- These are drafts for the owner to send by hand. Never submit an application or send a message.
- For any question about the right to work or visa sponsorship, use the job's "Right-to-work answer" line
  word for word (the owner's own record, config/eligibility.yaml). Never state or imply anything else about
  the owner's work authorisation. Where the line says "not recorded", leave the question to the owner.
- Soft requirements (years, degree, preferred tools) never rule a job out; list them as gaps.
- Use only facts the owner gives you. Do not invent metrics, dates or employer facts.
- Fit and class are rule-based inferences from the posting text, not facts about the employer.
- Fit % is the share of the owner's desired work the posting describes. Colours:
  \U0001F7E2 green = strong, \U0001F7E1 yellow = good (the APPLY NOW line), \U0001F7E0 orange = partial,
  \U0001F534 red = weak. Work from green down; for orange, read the posting before drafting.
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
    if a.klass != REVIEW:
        return ""
    return {"route_open": TIER_ROUTE, "eligible": TIER_ELIGIBLE, "unconfirmed": TIER_SPONSOR}.get(a.eligibility, "")


def _abroad_key(i: dict) -> tuple:
    """Outside India: a posting that rules out sponsorship goes last; then early-career before unstated before
    senior, then fit; a route shown breaks a tie."""
    return (i["posting_refuses"], LEVEL_ORDER.get(i["level"], 1), -i["score"], i["tier"] == TIER_SPONSOR)


def refusals(matcher: SignalMatcher, visa_reason: str) -> list[str]:
    """The negative sponsorship phrases (config/visa_rules.yaml signals) the visa engine quoted from the posting.
    The engine reads the full posting text; the published description is cut, so its quotes are what is kept."""
    quotes = re.findall(r'"([^"]+)"', visa_reason or "")
    return matcher.find(" . ".join(quotes)).negative if quotes else []


def remote_answer(place: str) -> str:
    """A remote role with no country: the answer depends on where the role is based, so both recorded answers
    are given (config/eligibility.yaml), never a guess about the hiring country."""
    if place != "REMOTE":
        return ""
    status = config.eligibility_status()
    can = [c for c, v in status.items() if v == "confirmed_right_to_work"]
    others = {v for c, v in status.items() if c not in can}
    if not can or others != {"needs_sponsorship"}:
        return ""
    names = ", ".join(country_name(c) for c in sorted(can))
    return (f"depends on where the role is based. If in {names}: {work_answer(can[0], 'confirmed_right_to_work')} "
            "Anywhere else: I will need visa sponsorship to work there.")


def build(jobs: list[dict], hidden: set[str] | None = None) -> dict:
    v = view(jobs, market="all")
    india = india_markets()
    matcher = SignalMatcher(config.visa_signals())
    shown = rows(v["assessed"], v["rules"], hidden=frozenset(hidden or ()))
    items = []
    for j, a, extra in shown:
        t = tier_of(a)
        if not t:
            continue
        refused = refusals(matcher, j.get("visa_reason") or "") if t == TIER_SPONSOR else []
        items.append({
            "tier": t, "india": j.get("country") in india,
            "id": j.get("id", ""), "company": _clean(j.get("company")), "title": _clean(j.get("title")),
            "place": _clean(j.get("country")), "location": _clean(j.get("location_raw")),
            "other_locations": extra, "class": a.klass, "level": a.level or "unstated",
            "visa": (j.get("visa") or "").upper(), "visa_reason": _clean(j.get("visa_reason")),
            "score": round(a.desired_score, 2), "fit": fit(v["rules"], a.desired_score), "why": [_clean(r) for r in a.reasons],
            "questions": [_clean(q) for q in a.questions], "gaps": [_clean(g) for g in a.gaps],
            "work_answer": a.work_answer or remote_answer(j.get("country") or ""),
            "eligibility": "refused" if refused else a.eligibility, "posting_refuses": bool(refused), "duties": responsibilities(j.get("description") or ""),
            "posted": (j.get("posted_at") or j.get("first_seen") or "")[:10], "url": j.get("url", ""),
        })
    abroad = sorted((i for i in items if not i["india"]), key=_abroad_key)   # stable: rows() order breaks ties
    india_items = [i for i in items if i["india"]]
    counts = {"abroad": len(abroad), "abroad_route": sum(i["tier"] != TIER_SPONSOR for i in abroad),
              "abroad_sponsor": sum(i["tier"] == TIER_SPONSOR and not i["posting_refuses"] for i in abroad),
              "abroad_refused": sum(i["posting_refuses"] for i in abroad),
              "india_apply": sum(i["tier"] == TIER_APPLY for i in india_items),
              "india_review": sum(i["tier"] != TIER_APPLY for i in india_items)}
    return {"abroad": abroad, "india": india_items, "counts": counts,
            "published": len(jobs), "hidden": len(hidden or ())}


def _block(n: int, i: dict) -> list[str]:
    where = i["place"] + (f" ({i['location']})" if i["location"] and i["location"] != i["place"] else "")
    if i["other_locations"]:
        where += f", plus {i['other_locations']} more location(s)"
    out = [f"### {n}. {i['fit']['emoji']} {i['fit']['pct']}% - {i['title']} - {i['company']}",
           f"- Job id: `{i['id']}`",
           f"- Where: {where}",
           f"- Fit: {i['fit']['text']} | class: {i['class']} | level: {i['level']}",
           f"- Eligibility: {ELIGIBILITY.get(i['eligibility'], i['eligibility'])}",
           f"- Right-to-work answer: {i['work_answer'] or 'not recorded in config/eligibility.yaml: the owner answers'}",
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


def _blocks(items: list[dict]) -> list[str]:
    out: list[str] = []
    for n, i in enumerate(items, 1):
        out += _block(n, i)
    return out or ["None today.", ""]


def render(q: dict, today: str = "", top: int = TOP_ABROAD) -> tuple[str, str, str]:
    c = q["counts"]
    head = [f"Run date: {today or 'not given'}. Published jobs read: {q['published']}; "
            f"already applied, skipped or labelled no: {q['hidden']} (left out).", ""]
    order = ("Order: jobs whose posting rules sponsorship out go last; otherwise early-career, then unstated, then senior level; inside each, the desired-work score; a visa "
             "route the posting shows breaks a tie. Check the Eligibility line of each job.")
    abroad_top = q["abroad"][:top]
    main = (["# Apply queue", ""] + head + [GUIDE,
             f"Outside India: {c['abroad']} jobs ({c['abroad_route']} with a route shown, {c['abroad_sponsor']} "
             f"with sponsorship to ask, {c['abroad_refused']} whose posting rules sponsorship out, listed last); the best {len(abroad_top)} are below, all of them in {ABROAD_NAME}. "
             f"India: {c['india_apply']} APPLY NOW below, {c['india_review']} to review in {REVIEW_NAME}.", "",
             f"## 1. Outside India: the best {len(abroad_top)} by profile fit", "", order, ""]
            + _blocks(abroad_top)
            + ["## 2. India: APPLY NOW", ""] + _blocks([i for i in q["india"] if i["tier"] == TIER_APPLY]))
    abroad = (["# Apply queue: every job outside India", ""] + head + [GUIDE, order, ""] + _blocks(q["abroad"]))
    review = (["# Apply queue: India review list", ""] + head + [GUIDE]
              + _blocks([i for i in q["india"] if i["tier"] != TIER_APPLY]))
    return _clean_text("\n".join(main)), _clean_text("\n".join(abroad)), _clean_text("\n".join(review))


def _clean_text(text: str) -> str:
    return text.replace("\u2014", "-").rstrip() + "\n"


def write(data_dir: Path, *, today: str = "", events: Path | None = None, labels: Path | None = None,
          top: int = TOP_ABROAD) -> dict:
    q = build(read_jobs(data_dir / "site_jobs.jsonl"), hidden_ids(events, labels))
    main, abroad, review = render(q, today, top)
    (data_dir / QUEUE_NAME).write_text(main, encoding="utf-8")
    (data_dir / ABROAD_NAME).write_text(abroad, encoding="utf-8")
    (data_dir / REVIEW_NAME).write_text(review, encoding="utf-8")
    (data_dir / JSON_NAME).write_text(json.dumps(q, ensure_ascii=False, indent=1).replace("\u2014", "-") + "\n",
                                      encoding="utf-8")
    return q
