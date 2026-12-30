"""Apply queue: the jobs worth acting on, written for a chat assistant (ChatGPT, Claude) to read.

Reads data/site_jobs.jsonl and writes, next to it:
  apply_today.md          the short list to start from: the best `today_top` jobs in Europe and the same number in India,
                          each with its whole posting, so one attached file is enough (today_jobs says which qualify)
  apply_queue.md          1. the best `top` jobs outside India and the separate markets, by profile fit;
                          2. India APPLY NOW; 3. the best `separate_top` of each separate market
  apply_queue_abroad.md   every APPLY NOW and REVIEW job outside India and the separate markets, same order
  apply_queue_<cc>.md     every APPLY NOW and REVIEW job of one separate market (config/preferences.yaml
                          apply_queue.separate_markets, for example apply_queue_us.md)
  apply_queue_review.md   REVIEW jobs in India (a market where the owner has confirmed right to work)
  apply_queue.json        every listed job with its fields (without the posting text)
  jd/<id>.md              one file per job listed in apply_queue.md and per APPLY NOW job: the job's lines
                          plus the whole posting, read from the employer's board (shortlist/fulltext.py, kept in
                          data/job_texts.jsonl), else the published copy marked as cut; for the assistant to
                          tailor from (slice Q.3)
Outside India the owner applies everywhere the profile fits: with config/eligibility.yaml
apply_when_posting_silent, a posting silent on visas can be APPLY NOW (shortlist/rules.py, sponsor_ask), and a
REVIEW job with no visa route is listed too, marked "sponsorship to ask"; one whose posting rules sponsorship out (the visa engine's
quote matches a negative signal) is marked so and goes last. Otherwise early-career roles in the owner's first
family come first, then early-career before unstated before senior, then the desired-work score; a visa route the
posting shows breaks a tie. Classes come from the same rules as the shortlist page (shortlist/rules.py), with one
check on top: where the whole posting was read and it requires a language the owner does not speak at that level,
APPLY NOW becomes REVIEW, with the reason. No job becomes APPLY NOW on an assumed status. TECHNICAL STRETCH and
SKIP are not listed.
Jobs the owner applied to or skipped, or labelled "no", are left out. No AI call, nothing sent. Drafts only.
"""

from __future__ import annotations

import json
from pathlib import Path

from jobcopilot import config
from jobcopilot.collect.publish import SITE_DESCRIPTION_LIMIT
from jobcopilot.enrich.requirements import coding_asked, required_languages, years_asked
from jobcopilot.match.s0 import S0Rules
from jobcopilot.models import STORED_DESCRIPTION_LIMIT, role_key

from jobcopilot.shortlist.build import _clean, india_markets, read_jobs, responsibilities, rows, view
from jobcopilot.shortlist.rules import APPLY_NOW, CODING_HEAVY, LEVEL_ORDER, REVIEW, country_name, fit, work_answer

TODAY_NAME = "apply_today.md"
QUEUE_NAME = "apply_queue.md"
TODAY_PER_EMPLOYER = 2   # one employer may not fill the short list
TODAY_MAX_YEARS = 3      # a posting that asks more is in apply_queue.md, not in the short list
ABROAD_NAME = "apply_queue_abroad.md"
REVIEW_NAME = "apply_queue_review.md"
JSON_NAME = "apply_queue.json"
JD_DIR = "jd"
TEXTS_NAME = "job_texts.jsonl"   # full posting texts read by shortlist/fulltext.py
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
- Tailor from the job's "Full job description" file: it holds the whole posting, not a summary.
- Fit and class are rule-based inferences from the posting text, not facts about the employer.
- Fit % is the share of the owner's desired work the posting describes. Colours:
  \U0001F7E2 green = strong, \U0001F7E1 yellow = good (the APPLY NOW line), \U0001F7E0 orange = partial,
  \U0001F534 red = weak. Work from green down; for orange, read the posting before drafting.
"""


def hidden_ids(events_path: Path | None, labels_path: Path | None, jobs: list[dict] | None = None) -> set[str]:
    """Jobs the owner applied to or skipped (last decision), or labelled "no", and with `jobs` the same roles
    under another id (site/store.py hidden_jobs)."""
    from jobcopilot.site import store

    events = store.read_events(events_path) if events_path and events_path.exists() else []
    labels = store.read_labels(labels_path) if labels_path and labels_path.exists() else {}
    return store.hidden_jobs(jobs or [], events, labels)


def with_triage(jobs: list[dict], data_dir: Path) -> list[dict]:
    """The jobs with the AI triage verdict where there is one, so the queue and the site give one class."""
    from jobcopilot.site import store

    triage = store.load_sidecar("s2.jsonl", data_dir)
    return [dict(j, ai_verdict=triage[j["id"]].get("verdict", "")) if j.get("id") in triage else j for j in jobs]


def tier_of(a) -> str:
    if a.klass == APPLY_NOW:
        return TIER_APPLY
    if a.klass != REVIEW:
        return ""
    return {"route_open": TIER_ROUTE, "eligible": TIER_ELIGIBLE, "sponsor_ask": TIER_SPONSOR,
            "unconfirmed": TIER_SPONSOR}.get(a.eligibility, "")


def _abroad_key(i: dict) -> tuple:
    """Outside India: a posting that rules out sponsorship goes last; APPLY NOW before REVIEW; an early-career
    role in the owner's first family before others; an employer found by exact name on an official sponsor
    register before others; then early-career before unstated before senior, then fit; a route shown breaks a tie."""
    exact_licence = bool(i.get("licence")) and i["licence"]["strength"] == "exact"
    return (i["posting_refuses"], i["tier"] != TIER_APPLY, not i["first_target"], not exact_licence, LEVEL_ORDER.get(i["level"], 1),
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
    return sorted(config.separate_markets())


def separate_top() -> int:
    return int((config.preferences().get("apply_queue") or {}).get("separate_top", 50))


def today_top() -> int:
    return int((config.preferences().get("apply_queue") or {}).get("today_top", 10))


def file_name(market: str) -> str:
    return f"apply_queue_{market.lower()}.md"


def description_url() -> str:
    """Where a job's file can be opened from outside the site: config/preferences.yaml
    apply_queue.description_url with {id}, or ""."""
    return str((config.preferences().get("apply_queue") or {}).get("description_url") or "")


def jd_name(job_id: str) -> str:
    return f"{JD_DIR}/{job_id}.md"


def read_texts(path: Path) -> dict[str, str]:
    """Job id -> full posting text from data/job_texts.jsonl; {} when the file is missing."""
    from jobcopilot.shortlist import fulltext

    return {i: r["text"] for i, r in fulltext.load(path).items() if r.get("text")}


def build(jobs: list[dict], hidden: set[str] | None = None, registers=None, texts: dict[str, str] | None = None) -> dict:
    """`registers`: registry.sponsors.Registers, the saved UK and NL sponsor registers, or None.
    `texts`: job id -> full posting text (data/job_texts.jsonl); a job without one keeps its own description."""
    texts = texts or {}
    # Years and coding are read again from the whole posting where the queue has it: the stored copy is cut.
    jobs = [dict(j, years_asked=years_asked(texts[j["id"]]) or j.get("years_asked"), coding_asked=coding_asked(texts[j["id"]]))
            if texts.get(j.get("id", "")) else j for j in jobs]
    v = view(jobs, market="every")
    india = india_markets()
    apart = separate_markets()
    shown = rows(v["assessed"], v["rules"], hidden=frozenset(hidden or ()))
    s0 = S0Rules()
    items = []
    for j, a, extra in shown:
        # The published copy is cut, so a language asked for near the end is only seen in the whole posting.
        missing = s0.missing_language(required_languages(texts.get(j.get("id", ""), "")))
        if missing:
            a.gaps.append(f"language: {missing} (read in the whole posting)")
            if a.klass == APPLY_NOW:
                a.klass = REVIEW
        refused = a.posting_refuses
        if a.eligibility == "sponsor_ask":      # so is a line that rules sponsorship out
            says = v["rules"].visa_signals.find(texts.get(j.get("id", ""), "")).negative
            if says:
                refused, a.klass = True, REVIEW
                a.questions = [q for q in a.questions if not q.startswith("the posting says nothing about visas")]
                a.reasons = [r for r in a.reasons if not r.startswith("posting silent on visas")]
                a.reasons.append(f"the whole posting says: \"{says[0]}\"")
        t = tier_of(a)
        if not t:
            continue
        items.append({
            "tier": t, "india": j.get("country") in india, "first_target": a.first_target, "target": a.target,
            "coding": a.coding, "years": j.get("years_asked"),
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
            "text": texts.get(j.get("id", "")) or j.get("description") or "",
            # the published copy is cut at 1,500 characters and the working file at 2,000
            "text_cut": not texts.get(j.get("id", "")) and len(j.get("description") or "") in (
                SITE_DESCRIPTION_LIMIT, STORED_DESCRIPTION_LIMIT),
        })
    ordered = sorted((i for i in items if not i["india"]), key=_abroad_key)   # stable: rows() order breaks ties
    abroad = [i for i in ordered if i["place"] not in apart]
    separate = {m: [i for i in ordered if i["place"] == m] for m in apart}
    india_items = sorted((i for i in items if i["india"]), key=lambda i: i["tier"] != TIER_APPLY)   # keeps rows() order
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


def today_jobs(q: dict, top: int) -> dict[str, list[dict]]:
    """The short list, titles of the target families first, then in queue order: APPLY NOW, at least a yellow fit, the
    whole posting read, at most TODAY_MAX_YEARS years asked, not coding-heavy, no more than TODAY_PER_EMPLOYER of one
    employer and none of `applied_employers`. A job left out here is still in apply_queue.md."""
    applied = {role_key(c, "")[0] for c in (config.preferences().get("apply_queue") or {}).get("applied_employers") or []}
    line = float(config.target_profile()["thresholds"]["apply_match"])
    europe = set(config.preferences()["markets"]["europe"])
    out = {}
    for name, items in (("Europe", [i for i in q["abroad"] if i["place"] in europe]), ("India", q["india"])):
        picked, employers = [], {}
        for i in sorted(items, key=lambda i: not i["target"]):   # stable: queue order inside each
            who = role_key(i["company"], "")[0]
            if (i["tier"] != TIER_APPLY or i["score"] < line or i["text_cut"] or not i["text"] or who in applied
                    or i["coding"] >= CODING_HEAVY or (i["years"] or 0) > TODAY_MAX_YEARS or employers.get(who, 0) >= TODAY_PER_EMPLOYER):
                continue
            employers[who] = employers.get(who, 0) + 1
            picked.append(i)
        out[name] = picked[:top]
    return out


def today_text(q: dict, head: list[str], top: int) -> str:
    lists = today_jobs(q, top)
    out = ["# Apply today", "", *head, GUIDE.replace('- Tailor from the job\'s "Full job description" file: it holds the whole posting, not a summary.\n', ""),
           "Each posting is in this file, below its job's lines. Start here. " + " and ".join(f"{len(x)} jobs in {m}" for m, x in lists.items()) + ", best first, each with "
           f"its whole posting. The longer list is {QUEUE_NAME}. A job leaves when the owner marks it applied or "
           "skipped on the site, or when its board closes it; the next one moves up.", ""]
    for m, x in lists.items():
        out += [f"## {m}", ""] + [f"{n}. {i['title']} - {i['company']} ({i['location'] or i['place']}): {i['url']}"
                                 for n, i in enumerate(x, 1)] + ["" if x else "None today.", ""]
    for m, x in lists.items():
        for n, i in enumerate(x, 1):
            block = _block(n, {**i, "jd": "", "duties": []})
            block[0] = block[0].replace("### ", f"## {m} ")
            out += block + ["### Full posting", "", i["text"].strip(), ""]
    return "\n".join(out)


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
    if i.get("jd"):
        url = description_url()
        out.append(f"- Full job description: `data/{i['jd']}` on the data branch"
                   + (f": {url.replace('{id}', i['id'])}" if url else ""))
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
    with_jd = _mark_jd(q, top, sep_top)
    head = [f"Run date: {today or 'not given'}. Published jobs read: {q['published']}; "
            f"already applied, skipped or labelled no: {q['hidden']}; closed on the employer's own board: "
            f"{q.get('closed', 0)} (both left out).", ""]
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
    files[TODAY_NAME] = _clean_text(today_text(q, head, today_top()))
    for i in with_jd:
        files[i["jd"]] = jd_text(i, today)
    return files


def jd_text(i: dict, today: str = "") -> str:
    """One job's file: its queue lines, then the whole posting as published by the employer."""
    body = (i.get("text") or "").strip()
    lines = _block(0, {**i, "jd": ""})
    lines[0] = f"# {i['fit']['emoji']} {i['fit']['pct']}% - {i['title']} - {i['company']}"
    note = ("Cut: only the start of this posting could be read here. Open the apply link and paste the rest."
            if i.get("text_cut") else "The posting text as the employer published it (rule-based lines above are inferences).")
    return _clean_text("\n".join(
        lines + [f"Run date: {today or 'not given'}.", "", GUIDE, "## Full job description", "",
                 note, "", body or "No posting text was published for this job: open the apply link.", ""]))


def _mark_jd(q: dict, top: int, sep_top: int) -> list[dict]:
    """The jobs that get a file: every job in apply_queue.md and every APPLY NOW job. Sets item["jd"]."""
    chosen = q["abroad"][:top] + [i for i in q["india"] if i["tier"] == TIER_APPLY]
    for m, x in q["separate"].items():
        chosen += x[:sep_top]
    chosen += [i for i in q["abroad"] + [j for x in q["separate"].values() for j in x] if i["tier"] == TIER_APPLY]
    out, seen = [], set()
    for i in chosen:
        if i["id"] and i["id"] not in seen:
            seen.add(i["id"])
            i["jd"] = jd_name(i["id"])
            out.append(i)
    return out


def _clean_text(text: str) -> str:
    return text.replace("\u2014", "-").rstrip() + "\n"


def write(data_dir: Path, *, today: str = "", events: Path | None = None, labels: Path | None = None,
          top: int = TOP_ABROAD, registers: Path | None = None, fetch_texts: bool = False,
          fetch=None, budget: float | None = None) -> dict:
    """`registers`: the saved sponsor registers (default data/sponsor_registers.json, used when present).
    `fetch_texts`: read the full posting of each job that gets a file from its employer's board
    (shortlist/fulltext.py; `fetch` and `budget` for tests); otherwise only texts already in data/job_texts.jsonl."""
    from jobcopilot.registry.sponsors import SNAPSHOT_NAME, Registers
    from jobcopilot.shortlist import fulltext

    regs = Registers.load(registers or data_dir / SNAPSHOT_NAME)
    jobs = with_triage(read_jobs(data_dir / "site_jobs.jsonl"), data_dir)
    hidden = hidden_ids(events, labels, jobs)
    closed = {i for i, r in fulltext.load(data_dir / TEXTS_NAME).items() if r.get("closed")}
    texts = read_texts(data_dir / TEXTS_NAME)
    q = build(jobs, hidden | closed, regs, texts)
    if fetch_texts:
        by_id = {j.get("id", ""): j for j in jobs}
        chosen = [by_id[i["id"]] for i in _mark_jd(q, top, separate_top()) if i["id"] in by_id]
        res = fulltext.fill(chosen, data_dir / TEXTS_NAME, today=today, fetch=fetch,
                            budget=fulltext.DEFAULT_BUDGET if budget is None else budget,
                            keep_closed={j.get("id", "") for j in jobs})
        texts = res.pop("texts")
        newly = res.pop("closed_ids") - closed
        if newly:   # jobs whose board says they are gone leave the queue; the next ones move up
            closed |= newly
            q = build(jobs, hidden | closed, regs, texts)
        else:
            for i in q["abroad"] + q["india"] + [j for x in q["separate"].values() for j in x]:
                if texts.get(i["id"]):
                    i["text"], i["text_cut"] = texts[i["id"]], False
        q["texts"] = res
    listed = {j.get("id", "") for j in jobs}
    q["closed"] = len(closed & listed)
    q["hidden"] = len(hidden - closed)
    jd_dir = data_dir / JD_DIR
    jd_dir.mkdir(exist_ok=True)
    for old in jd_dir.glob("*.md"):   # applied and skipped jobs leave with their files
        old.unlink()
    files = render(q, today, top)
    for name, text in files.items():
        (data_dir / name).write_text(text, encoding="utf-8")
    q["jd_files"] = sum(1 for n in files if n.startswith(JD_DIR + "/"))
    q["jd_cut"] = sum(1 for i in q["abroad"] + q["india"] + [j for x in q["separate"].values() for j in x]
                      if i.get("jd") and i.get("text_cut"))
    (data_dir / JSON_NAME).write_text(json.dumps(strip_text(q), ensure_ascii=False, indent=1).replace("\u2014", "-")
                                      + "\n", encoding="utf-8")
    return q


def strip_text(q: dict) -> dict:
    """The queue without the posting texts (they are in jd/<id>.md), for apply_queue.json."""
    def slim(items):
        return [{k: v for k, v in i.items() if k not in ("text", "text_cut")} for i in items]
    return {**q, "abroad": slim(q["abroad"]), "india": slim(q["india"]),
            "separate": {m: slim(x) for m, x in q["separate"].items()}}
