"""Apply queue: the jobs worth acting on, written for a chat assistant (ChatGPT, Claude) to read.

Reads data/site_jobs.jsonl and writes, next to it:
  apply_queue.md          1. the best `top` jobs outside India and the separate markets, by profile fit;
                          2. India APPLY NOW; 3. the best `separate_top` of each separate market
  apply_queue_abroad.md   every APPLY NOW and REVIEW job outside India and the separate markets, same order
  apply_queue_<cc>.md     every APPLY NOW and REVIEW job of one separate market (config/preferences.yaml
                          apply_queue.separate_markets, for example apply_queue_us.md)
  apply_queue_review.md   REVIEW jobs in India (a market where the owner has confirmed right to work)
  apply_queue.json        every listed job with its fields
Outside India the owner applies everywhere the profile fits: with config/eligibility.yaml
apply_when_posting_silent, a posting silent on visas can be APPLY NOW (shortlist/rules.py, sponsor_ask), and a
REVIEW job with no visa route is listed too, marked "sponsorship to ask"; one whose posting rules sponsorship out (the visa engine's
quote matches a negative signal) is marked so and goes last. Otherwise early-career before unstated before
senior, then the desired-work score; a visa route the posting shows breaks a tie. Classes come from the same rules as the shortlist page (shortlist/rules.py) and are
not changed here: no job becomes APPLY NOW on an assumed status. TECHNICAL STRETCH and SKIP are not listed.
Jobs the owner applied to or skipped, or labelled "no", are left out. No AI call, nothing sent. Drafts only.
"""

from __future__ import annotations

import json
from pathlib import Path

from jobcopilot import config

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
               "sponsor_ask": "posting silent on visas: apply and ask the employer about sponsorship "
                              "(your choice, config/eligibility.yaml apply_when_posting_silent)",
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
    return {"route_open": TIER_ROUTE, "eligible": TIER_ELIGIBLE, "sponsor_ask": TIER_SPONSOR,
            "unconfirmed": TIER_SPONSOR}.get(a.eligibility, "")


def _abroad_key(i: dict) -> tuple:
    """Outside India: a posting that rules out sponsorship goes last; APPLY NOW before REVIEW; an employer found
    by exact name on an official sponsor register before others; then early-career before unstated before
    senior, then fit; a route shown breaks a tie."""
    exact_licence = bool(i.get("licence")) and i["licence"]["strength"] == "exact"
    return (i["posting_refuses"], i["tier"] != TIER_APPLY, not exact_licence, LEVEL_ORDER.get(i["level"], 1),
            -i["score"], i["tier"] == TIER_SPONSOR)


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


def separate_markets() -> list[str]:
    """Markets with their own file and section (config/preferences.yaml apply_queue.separate_markets)."""
    cfg = config.preferences().get("apply_queue") or {}
    return [str(c).upper() for c in cfg.get("separate_markets") or []]


def separate_top() -> int:
    return int((config.preferences().get("apply_queue") or {}).get("separate_top", 50))


def file_name(market: str) -> str:
    return f"apply_queue_{market.lower()}.md"


def build(jobs: list[dict], hidden: set[str] | None = None, registers=None) -> dict:
    """`registers`: registry.sponsors.Registers, the saved UK and NL sponsor registers, or None."""
    v = view(jobs, market="all")
    india = india_markets()
    apart = separate_markets()
    shown = rows(v["assessed"], v["rules"], hidden=frozenset(hidden or ()))
    items = []
    for j, a, extra in shown:
        t = tier_of(a)
        if not t:
            continue
        refused = a.posting_refuses
        items.append({
            "tier": t, "india": j.get("country") in india,
            "id": j.get("id", ""), "company": _clean(j.get("company")), "title": _clean(j.get("title")),
            "place": _clean(j.get("country")), "location": _clean(j.get("location_raw")),
            "other_locations": extra, "class": a.klass, "level": a.level or "unstated",
            "visa": (j.get("visa") or "").upper(), "visa_reason": _clean(j.get("visa_reason")),
            "score": round(a.desired_score, 2), "fit": fit(v["rules"], a.desired_score), "why": [_clean(r) for r in a.reasons],
            "questions": [_clean(q) for q in a.questions], "gaps": [_clean(g) for g in a.gaps],
            "work_answer": a.work_answer or remote_answer(j.get("country") or ""),
            "licence": registers.licence(j.get("company") or "", j.get("country") or "") if registers else None,
            "eligibility": "refused" if refused else a.eligibility, "posting_refuses": bool(refused), "duties": responsibilities(j.get("description") or ""),
            "posted": (j.get("posted_at") or j.get("first_seen") or "")[:10], "url": j.get("url", ""),
        })
    ordered = sorted((i for i in items if not i["india"]), key=_abroad_key)   # stable: rows() order breaks ties
    abroad = [i for i in ordered if i["place"] not in apart]
    separate = {m: [i for i in ordered if i["place"] == m] for m in apart}
    india_items = [i for i in items if i["india"]]
    counts = {"abroad": len(abroad), "abroad_apply": sum(i["tier"] == TIER_APPLY for i in abroad),
              "abroad_review": sum(i["tier"] != TIER_APPLY and not i["posting_refuses"] for i in abroad),
              "abroad_refused": sum(i["posting_refuses"] for i in abroad),
              "india_apply": sum(i["tier"] == TIER_APPLY for i in india_items),
              "india_review": sum(i["tier"] != TIER_APPLY for i in india_items),
              "licensed": {k: sum(1 for i in ordered if i.get("licence") and i["licence"]["strength"] == k)
                           for k in ("exact", "short name", "approximate")},
              "separate": {m: {"jobs": len(x), "apply": sum(i["tier"] == TIER_APPLY for i in x)}
                           for m, x in separate.items()}}
    return {"abroad": abroad, "separate": separate, "india": india_items, "counts": counts,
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
           *([licence_line(i["licence"])] if i.get("licence") else []),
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


def licence_line(lic: dict) -> str:
    """The register's own entry as evidence, with its source; never more than the register says."""
    when = f"published {lic['published']}, " if lic.get("published") else ""
    caution = {"exact": "", "short name": " Short name: check the entry is this employer.",
               "approximate": " Approximate name match: check the entry is this employer."}[lic["strength"]]
    detail = f" ({lic['detail']})" if lic.get("detail") else ""
    return (f"- Sponsor licence: employer found on the {lic['register']} as \"{lic['entry']}\"{detail}; "
            f"source {lic['source']} ({when}read {lic['read']}). A licence shows the employer can sponsor, not that "
            f"it will for this role: still ask.{caution}")


def _blocks(items: list[dict]) -> list[str]:
    out: list[str] = []
    for n, i in enumerate(items, 1):
        out += _block(n, i)
    return out or ["None today.", ""]


def render(q: dict, today: str = "", top: int = TOP_ABROAD, sep_top: int | None = None) -> dict[str, str]:
    """File name -> Markdown text."""
    c = q["counts"]
    sep_top = separate_top() if sep_top is None else sep_top
    head = [f"Run date: {today or 'not given'}. Published jobs read: {q['published']}; "
            f"already applied, skipped or labelled no: {q['hidden']} (left out).", ""]
    order = ("Order: APPLY NOW first, jobs whose posting rules sponsorship out last; then employers found by exact name "
             "on an official sponsor register (UK, Netherlands); otherwise early-career, then unstated, then "
             "senior level; inside each, the desired-work score; a visa route the posting shows breaks a tie. "
             "Check the Eligibility line of each job.")
    apart = list(q["separate"])
    apart_names = ", ".join(country_name(m) for m in apart)
    abroad_top = q["abroad"][:top]
    where = "Outside India" + (f" and {apart_names}" if apart else "")
    summary = (f"{where}: {c['abroad']} jobs ({c['abroad_apply']} APPLY NOW, {c['abroad_review']} to review, "
               f"{c['abroad_refused']} whose posting rules sponsorship out, listed last); the best {len(abroad_top)} "
               f"are in section 1, all of them in {ABROAD_NAME}. India: {c['india_apply']} APPLY NOW in section 2, "
               f"{c['india_review']} to review in {REVIEW_NAME}.")
    lic = c.get("licensed") or {}
    if any(lic.values()):
        summary += (f" Employers found on an official sponsor register (UK, Netherlands): {lic['exact']} jobs by exact "
                    f"name, {lic['short name']} by a short name and {lic['approximate']} by an approximate name to check.")
    for m in apart:
        sc = c["separate"][m]
        summary += (f" {country_name(m)[:1].upper() + country_name(m)[1:]} (listed apart by your choice, config/preferences.yaml): {sc['jobs']} jobs, "
                    f"{sc['apply']} APPLY NOW, in {file_name(m)}.")
    main = (["# Apply queue", ""] + head + [GUIDE, summary, "",
             f"## 1. {where}: the best {len(abroad_top)} by profile fit", "", order, ""]
            + _blocks(abroad_top)
            + ["## 2. India: APPLY NOW", ""] + _blocks([i for i in q["india"] if i["tier"] == TIER_APPLY]))
    files = {}
    for n, m in enumerate(apart, 3):
        title = country_name(m)[:1].upper() + country_name(m)[1:]
        main += [f"## {n}. {title} (listed apart): the best {min(sep_top, len(q['separate'][m]))} by "
                 "profile fit", "", f"All of them are in {file_name(m)}. Their requirements also show what similar "
                 "roles ask for elsewhere.", ""] + _blocks(q["separate"][m][:sep_top])
        files[file_name(m)] = _clean_text("\n".join(
            [f"# Apply queue: {title} (listed apart)", ""] + head + [GUIDE, order, ""]
            + _blocks(q["separate"][m])))
    files[QUEUE_NAME] = _clean_text("\n".join(main))
    files[ABROAD_NAME] = _clean_text("\n".join(
        [f"# Apply queue: every job {where[0].lower() + where[1:]}", ""] + head + [GUIDE, order, ""]
        + _blocks(q["abroad"])))
    files[REVIEW_NAME] = _clean_text("\n".join(["# Apply queue: India review list", ""] + head + [GUIDE]
                                               + _blocks([i for i in q["india"] if i["tier"] != TIER_APPLY])))
    return files


def _clean_text(text: str) -> str:
    return text.replace("\u2014", "-").rstrip() + "\n"


def write(data_dir: Path, *, today: str = "", events: Path | None = None, labels: Path | None = None,
          top: int = TOP_ABROAD, registers: Path | None = None) -> dict:
    """`registers`: the saved sponsor registers (default data/sponsor_registers.json, used when present)."""
    from jobcopilot.registry.sponsors import SNAPSHOT_NAME, Registers

    regs = Registers.load(registers or data_dir / SNAPSHOT_NAME)
    q = build(read_jobs(data_dir / "site_jobs.jsonl"), hidden_ids(events, labels), regs)
    for name, text in render(q, today, top).items():
        (data_dir / name).write_text(text, encoding="utf-8")
    (data_dir / JSON_NAME).write_text(json.dumps(q, ensure_ascii=False, indent=1).replace("\u2014", "-") + "\n",
                                      encoding="utf-8")
    return q
