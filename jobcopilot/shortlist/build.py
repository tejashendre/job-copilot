"""Daily shortlist for the Europe view: reads data/site_jobs.jsonl, writes data/shortlist_europe.md.

Facts come from the posting and the visa engine. Inferences (score, class, pick) are labelled as such.
Nothing is applied for or sent. The output is a reading list for Tejas.
"""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path

from jobcopilot import config
from jobcopilot.collect.common import country_from_location, country_iso
from jobcopilot.shortlist.rules import CLASS_ORDER, APPLY_NOW, REVIEW, Rules, assess

OUT_NAME = "shortlist_europe.md"


def _clean(text: str) -> str:
    """No em dash (U+2014) in anything written to the repo or shown to the user."""
    return str(text or "").replace("\u2014", "-").replace("\n", " ").strip()


def read_jobs(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def job_country(job: dict) -> str:
    """Published country code, else the country named in the location. Empty when unclear."""
    return (job.get("country") or "").upper() or country_iso(country_from_location(job.get("location_raw") or ""))


REMOTE = "REMOTE"   # shown in place of a country code for a remote role with no country


def region_pattern(terms: list[str]) -> re.Pattern | None:
    return re.compile(r"\b(?:" + "|".join(re.escape(t.lower()) for t in terms) + r")\b") if terms else None


_REMOTE_WORDS = re.compile(r"remote|job|work from home|wfh|anywhere|[\s\-,()/]")


def europe_place(country: str, location_raw: str, remote: str, europe: set[str] | frozenset[str],
                 region: re.Pattern | None) -> str:
    """Where a job sits in the Europe view: its country code, REMOTE for a remote role with no country whose
    location names an accepted region (preferences remote.accept_region_terms) or names no place at all,
    else "" (not in the view)."""
    c = (country or "").upper()
    if c:
        return c if c in europe else ""
    place = (location_raw or "").lower()
    if not (remote == "remote" or "remote" in place):
        return ""
    if region is not None and region.search(place):
        return REMOTE
    return REMOTE if not _REMOTE_WORDS.sub("", place) else ""


def europe_jobs(jobs: list[dict], europe: set[str], region: re.Pattern | None = None) -> list[dict]:
    out = []
    for j in jobs:
        place = europe_place(job_country(j), j.get("location_raw") or "", j.get("remote") or "", europe, region)
        if place:
            out.append(dict(j, country=place))
    return out


def reserve_ranker():
    """For the publish step: Job -> desired-work score when the job belongs in the Europe view, else None."""
    from jobcopilot.shortlist.rules import publish_score

    prefs = config.preferences()
    europe = frozenset(prefs["markets"]["europe"])
    region = region_pattern((prefs.get("remote") or {}).get("accept_region_terms") or [])
    rules = Rules(config.target_profile(), config.portfolio())

    def rank(job) -> float | None:
        if not europe_place(job.country, job.location_raw, job.remote, europe, region):
            return None
        return publish_score(rules, job.title, job.description)

    rank.minimum = rules.low
    return rank


def responsibilities(description: str, limit: int = 4) -> list[str]:
    """Lines from the posting's own responsibilities section, else sentences that say what the role does."""
    text = description or ""
    lines = [ln.strip(" -*•\t") for ln in re.split(r"\n+|(?<=\.)\s+(?=[A-Z])", text)]
    lines = [ln for ln in lines if ln]
    found, take = [], False
    for ln in lines:
        low = ln.lower()
        if re.search(r"\b(responsibilit|what you.ll do|your role|you will|what you will do)", low):
            take = True
            if len(ln) < 60:
                continue
        if take and len(found) < limit and 25 <= len(ln) <= 260:
            found.append(ln)
    if not found:
        found = [ln for ln in lines if re.search(r"\byou will\b|\byou\b.*\b(build|lead|own|drive)\b", ln, re.I)][:limit]
    return [_clean(x) for x in found[:limit]]


def _merge_same_role(pairs: list) -> list:
    """The same title at the same employer in several cities is one row: (job, assessment, extra locations)."""
    seen: dict[tuple, list] = {}
    rows: list[list] = []
    for j, a in pairs:
        key = (re.sub(r"[^a-z0-9]", "", (j.get("company") or "").lower()), (j.get("title") or "").strip().lower())
        if key in seen:
            seen[key][2] += 1
            continue
        row = [j, a, 0]
        seen[key] = row
        rows.append(row)
    return [tuple(r) for r in rows]


def view(jobs: list[dict], *, rules: Rules | None = None) -> dict:
    """Every Europe job with its assessment. Shared by the daily file and the website page."""
    profile = config.target_profile()
    rules = rules or Rules(profile, config.portfolio())
    owner = config.eligibility_status()
    assume = config.eligibility_assumption()
    prefs = config.preferences()
    europe = set(prefs["markets"]["europe"])
    pool = europe_jobs(jobs, europe, region_pattern((prefs.get("remote") or {}).get("accept_region_terms") or []))
    assessed = []
    for j in pool:
        status = owner.get(j["country"], "unknown")
        assumed = status == "unknown" and assume != "unknown"
        a = assess(j, rules, assume if assumed else status, assumed=assumed)
        if j["country"] == REMOTE:
            a.questions.append("remote role with no country stated: check the hiring region includes where you live")
        assessed.append((j, a))
    return {"rules": rules, "pool": pool, "assessed": assessed, "published": len(jobs),
            "unplaced": len(jobs) - len(pool) - sum(1 for j in jobs if job_country(j)) + sum(1 for j in pool if j["country"] != REMOTE), "status": profile.get("status", "draft"),
            "owner": owner, "assume": assume}


def rows(assessed: list, rules: Rules, *, classes: tuple = (APPLY_NOW, REVIEW), hidden=frozenset(), country: str = "") -> list:
    """Rows to show, best first: (job, assessment, extra locations). REVIEW needs the review_min score.
    No cap unless target_profile.thresholds.max_shown is a number."""
    picked = [(j, a) for j, a in assessed
              if a.klass in classes and j.get("id") not in hidden and (not country or j.get("country") == country)
              and (a.klass != REVIEW or a.desired_score >= rules.review_min)]
    picked.sort(key=lambda p: (CLASS_ORDER[p[1].klass], -p[1].desired_score))
    out = _merge_same_role(picked)
    return out if rules.max_shown is None else out[:rules.max_shown]


def build(data_dir: Path, *, today: str = "", rules: Rules | None = None) -> dict:
    result = view(read_jobs(data_dir / "site_jobs.jsonl"), rules=rules)
    rules, pool, assessed = result["rules"], result["pool"], result["assessed"]
    shown = rows(assessed, rules)
    counts: dict[str, int] = {}
    for _, a in assessed:
        counts[a.klass] = counts.get(a.klass, 0) + 1
    # Ranking change against the S1-only order (the published s1_score), same pool, same size.
    before = {j["id"] for j in sorted(pool, key=lambda j: -(j.get("s1_score") or 0))[:len(shown)]}
    after = {j["id"] for j, _, _ in shown}
    result.update(pool=len(pool), counts=counts, shown=shown, before_after_overlap=len(before & after),
                  labels=_label_check(assessed, data_dir.parent), today=today)
    return result


def _label_check(assessed: list, root: Path) -> dict:
    """Counts against the latest label per job (config/eval_labels.csv); see shortlist/evaluate.py."""
    from jobcopilot.shortlist.evaluate import evaluate
    from jobcopilot.site import store

    labels = store.read_labels(root / "config" / "eval_labels.csv")
    if not labels:
        return {"in_view": 0}
    return evaluate([j for j, _ in assessed], labels)


STALE_DAYS = 90      # the visa engine treats a rule checked longer ago than this as stale
WARN_DAYS = 21


def visa_rules_status(today: str) -> dict:
    """Which visa rules are stale or about to be. A stale rule can no longer open a route, so APPLY NOW
    under the cautious assumption dries up; only Tejas can re-read the official source and reset checked_on."""
    from datetime import date

    try:
        now = date.fromisoformat(today[:10])
    except ValueError:
        return {"stale": [], "soon": [], "warning": ""}
    stale, soon = [], []
    for rule in config.visa_rules():
        try:
            left = STALE_DAYS - (now - date.fromisoformat(str(rule.get("checked_on"))[:10])).days
        except ValueError:
            continue
        if left < 0:
            stale.append(rule["country"])
        elif left <= WARN_DAYS:
            soon.append(f"{rule['country']} in {left} days")
    parts = []
    if stale:
        parts.append("Visa rules now stale (no route can open): " + ", ".join(sorted(set(stale))))
    if soon:
        parts.append("Visa rules going stale: " + ", ".join(soon))
    warning = ". ".join(parts) + (". Re-read the official source and update checked_on in config/visa_rules.yaml." if parts else "")
    return {"stale": stale, "soon": soon, "warning": warning}


def render(result: dict) -> str:
    c = result["counts"]
    owner = result["owner"]
    unknown = sorted(k for k, v in owner.items() if v == "unknown")
    lines = [
        "# Daily shortlist: Europe",
        "",
        f"Run date: {result['today'] or 'not set'}. Published jobs read: {result['published']}. "
        f"Europe view: {result['pool']} jobs. Jobs with no clear country (not in this view): {result['unplaced']}.",
        "",
        f"Desired-work profile status: **{result['status']}**"
        + (" (not yet approved by Tejas; scores are a draft)" if result["status"] != "approved" else ""),
    ]
    if unknown and result.get("assume") == "needs_sponsorship":
        lines += ["", "**Right to work is not confirmed for: " + ", ".join(unknown) + " and every unlisted market.** "
                  "For those the list assumes you need a visa route (the cautious reading): APPLY NOW means a strong "
                  "match where the visa engine found an open route. Edit `config/eligibility.yaml` to change this."]
    elif unknown:
        lines += ["", "**No right to work is confirmed for some markets, so nothing there is APPLY NOW.** Fill "
                  "`config/eligibility.yaml`; the list then updates on the next run."]
    lines += ["",
              "Counts by class: " + "; ".join(f"{k} {v}" for k, v in sorted(c.items(), key=lambda kv: CLASS_ORDER[kv[0]])),
              f"Shown: {len(result['shown'])} (no cap: every job above the relevance thresholds). "
              f"Overlap with the S1-only top list: {result['before_after_overlap']} of {len(result['shown'])}.",
              ""]
    if not result["shown"]:
        lines += ["No job qualifies for this view today. Do not add weaker jobs to fill the list."]
    for i, (j, a, extra) in enumerate(result["shown"], 1):
        more = f" (also posted in {extra} other location{'s' if extra != 1 else ''})" if extra else ""
        lines += [
            f"## {i}. {_clean(j.get('title'))} at {_clean(j.get('company'))}{more}",
            f"- **Class:** {a.klass} (inference from the rules; score {a.desired_score:.2f}, not a probability of hiring)",
            f"- **Employer:** {_clean(j.get('company'))}   **Location:** {_clean(j.get('location_raw')) or j.get('country')}",
            f"- **Apply at employer:** {_clean(j.get('url'))}",
            f"- **Freshness (fact):** first seen {str(j.get('first_seen') or 'unknown')[:10]}; posted {str(j.get('posted_at') or 'date not given')[:10]}",
            "- **Actual responsibilities (from the posting):**",
        ]
        r = responsibilities(j.get("description") or "")
        lines += [f"  - {x}" for x in r] or ["  - none found in the posting text; read the posting"]
        lines.append(f"- **Eligibility (fact + your config):** visa verdict {j.get('visa') or 'none'}; "
                     f"state {a.eligibility}. {_clean(j.get('visa_reason'))[:200]}")
        lines.append("- **Matching evidence (inference):** " + ("; ".join(a.evidence) if a.evidence else "none in portfolio"))
        lines.append("- **Missing or unclear:** " + ("; ".join(a.gaps) if a.gaps else "nothing flagged"))
        for q in a.questions:
            lines.append(f"- **To clarify:** {_clean(q)}")
        lines.append(f"- **Interview pick (inference):** {a.project or 'none; do not claim a project'}")
        if a.claim_limit:
            lines.append(f"  - Claim limit: {a.claim_limit}")
        lines.append("- **Why it deserves attention (inference):** " + "; ".join(a.reasons))
        lines.append("")
    lab = result["labels"]
    lines += ["## Checks", ""]
    if lab.get("in_view"):
        lines.append(f"- Labelled jobs in this view: {lab['in_view']}. Shown and relevant: {lab['shown_relevant']} of "
                     f"{lab['shown']} shown; relevant jobs found: {lab['shown_relevant']} of {lab['relevant']}. "
                     "Counts only: too few labels to call this accuracy.")
    else:
        lines.append("- No labelled job is in this view, so nothing is measured against your labels.")
    warn = visa_rules_status(result.get("today") or "")["warning"]
    if warn:
        lines.append(f"- {warn}")
    lines.append("- Nothing here is applied for, sent or submitted. Drafts and reading only.")
    return _clean_block("\n".join(lines)) + "\n"


def _clean_block(text: str) -> str:
    return text.replace("\u2014", "-")


def write(data_dir: Path, *, today: str = "") -> dict:
    result = build(data_dir, today=today)
    out = data_dir / OUT_NAME
    out.write_text(render(result), encoding="utf-8")
    result["path"] = str(out)
    return result
