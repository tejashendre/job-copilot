"""Shortlist rules: desired work, eligibility and class. Pure functions, no I/O.

Order of the class decision (first match wins):
  SKIP            visa route CLOSED on the posting; cold-sales wording; too few desired responsibilities
  TECHNICAL STRETCH  technical core is the job (several hits in target_profile.technical_core)
  REVIEW / CLARIFY   eligibility not confirmed for the market; a form knockout question; medium match
  APPLY NOW       the title names a kind of role the owner wants (config/role_families.yaml apply_gate), a strong
                  desired-work match, and eligibility confirmed (or a sponsorship route is open)
A title outside the families (quota sales, engineering management), a student job, or a title that asks for a language
the owner does not speak is SKIP; so is a posting whose title and duties both name no family and that scores low.

Soft requirements (years, degrees, preferred tools, language levels above the owner's) never reach
this file as drops: they are listed as questions or gaps only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

APPLY_NOW = "APPLY NOW"
REVIEW = "REVIEW / CLARIFY"
STRETCH = "TECHNICAL STRETCH"
SKIP = "SKIP"
CLASS_ORDER = {APPLY_NOW: 0, REVIEW: 1, STRETCH: 2, SKIP: 3}
CODING_HEAVY = 3   # this many kinds of coding demand: listed after the other roles of its level, with a question
LEVEL_ORDER = {"early-career": 0, "": 1, "unstated": 1, "senior": 2}   # inside a class: entry-level roles first


def _pattern(phrases: list[str]) -> re.Pattern:
    alts = sorted({p.strip().lower() for p in phrases if p and p.strip()}, key=len, reverse=True)
    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(re.escape(a) for a in alts) + r")(?![a-z0-9])", re.I)


@dataclass
class Assessment:
    job_id: str
    klass: str
    desired_score: float
    groups: dict[str, int]          # desired-work group -> hits (capped at 2 per group in the score)
    tech_hits: int
    eligibility: str                # eligible | route_open | sponsor_ask | unconfirmed | closed
    reasons: list[str] = field(default_factory=list)      # facts and the rule that applied
    questions: list[str] = field(default_factory=list)    # what the owner must clarify
    gaps: list[str] = field(default_factory=list)         # asked by the posting, not evidenced in the profile
    evidence: list[str] = field(default_factory=list)     # evidence items that cover the matched groups
    project: str = ""               # the single interview pick
    claim_limit: str = ""           # what the interview pick may and may not claim
    level: str = ""                 # early-career | senior | unstated (match/families.py level_of_job)
    work_answer: str = ""           # the owner's right-to-work sentence from config/eligibility.yaml, if recorded
    posting_refuses: bool = False   # the visa engine quoted a phrase ruling sponsorship out (negative signal)
    target: bool = False            # a clear title of a target family (families.apply_kind)
    coding: int = 0                 # kinds of hands-on coding demand named (enrich/requirements.coding_asked)
    first_target: bool = False      # early-career, and the title names the owner's first family (listed first)


class Rules:
    """Compiled from config. Build once per run."""

    def __init__(self, profile: dict, portfolio_items: list[dict]):
        self.groups = {name: (float(spec.get("weight", 1)), list(spec.get("phrases") or []))
                       for name, spec in (profile.get("desired_work") or {}).items()}
        self.group_re = {name: _pattern(phr) for name, (_, phr) in self.groups.items()}
        self.labels = {name: str(spec.get("label") or name.replace("_", " "))
                       for name, spec in (profile.get("desired_work") or {}).items()}
        tech = profile.get("technical_core") or {}
        self.tech_re = _pattern(list(tech.get("phrases") or []))
        self.tech_min = int(tech.get("min_hits", 3))
        self.tech_title_re = _pattern(list(tech.get("title_phrases") or ["\x00"]))
        self.other_re = _pattern(list((profile.get("other_professions") or {}).get("title_phrases") or ["\x00"]))
        self.cold_re = _pattern(list((profile.get("cold_sales") or {}).get("phrases") or []))
        th = profile.get("thresholds") or {}
        self.low = float(th.get("low_match", 0.15))
        self.review_min = float(th.get("review_min", 0.25))
        self.apply_min = float(th.get("apply_match", 0.35))
        self.strong = float(th.get("strong_match", 0.50))
        # Owner decision (config/eligibility.yaml apply_when_posting_silent): a posting silent on visas is applied to.
        from jobcopilot import config as _config
        from jobcopilot.visa.signals import SignalMatcher

        self.apply_silent = _config.eligibility_apply_when_silent()
        self.visa_signals = SignalMatcher(_config.visa_signals())
        from jobcopilot.match.s0 import S0Rules
        self.s0 = S0Rules()                       # the owner's languages and the student-job switch
        self.apart = _config.separate_markets()   # markets kept apart: never APPLY NOW without an open route
        cap = th.get("max_shown")
        self.max_shown = None if cap is None else int(cap)  # None: no cap
        self.portfolio = portfolio_items
        self.max_score = sum(2 * w for w, _ in self.groups.values()) or 1.0

    def score(self, text: str) -> tuple[float, dict[str, int]]:
        hits, total = {}, 0.0
        for name, (weight, _) in self.groups.items():
            n = len(self.group_re[name].findall(text))
            if n:
                hits[name] = n
            total += min(n, 2) * weight
        return round(total / self.max_score, 4), hits


# Fit colours, best first: (name, emoji, word). The bands come from config thresholds (Rules.fit).
FIT_BANDS = (("green", "\U0001F7E2", "strong"), ("yellow", "\U0001F7E1", "good"),
             ("orange", "\U0001F7E0", "partial"), ("red", "\U0001F534", "weak"))


def fit(rules: Rules, score: float) -> dict:
    """The desired-work score as a fit percentage with a colour band: green from strong_match, yellow from
    apply_match (the APPLY NOW line), orange from review_min, red below. An inference from posting words only."""
    s = float(score or 0)
    i = 0 if s >= rules.strong else 1 if s >= rules.apply_min else 2 if s >= rules.review_min else 3
    colour, emoji, word = FIT_BANDS[i]
    return {"pct": round(s * 100), "colour": colour, "emoji": emoji, "word": word,
            "text": f"{emoji} {round(s * 100)}% fit ({word})"}


def publish_score(rules: Rules, title: str, description: str) -> float:
    """The desired-work score used to choose the Europe reserve; 0 for a title the shortlist would skip."""
    if rules.cold_re.search(title or "") or rules.other_re.search(title or ""):
        return 0.0
    return rules.score(f"{title or ''}\n{description or ''}")[0]


# The owner's answer to a right-to-work question, from a status recorded in config/eligibility.yaml.
# Also used by the application pack (apply/pack.py). An assumed status is never written as an answer.
AUTH_ANSWERS = {
    "confirmed_right_to_work": "Yes: I have the right to work in {where} without sponsorship.",
    "needs_sponsorship": "I will need visa sponsorship to work in {where}.",
}


def country_name(code: str) -> str:
    """"GB" -> "United Kingdom"; the first name the shared location parser knows, else the code itself."""
    from jobcopilot.collect.common import _COUNTRIES

    code = (code or "").upper()
    name = next((n for n, c in _COUNTRIES.items() if c == code), "")
    if not name:
        return code
    name = name.title().replace("Of", "of")
    return "the " + name if name.startswith(("United", "Netherlands", "Czech", "Philippines")) else name


def work_answer(country: str, owner_status: str) -> str:
    """The right-to-work sentence for one market, or "" when its status is not recorded."""
    template = AUTH_ANSWERS.get(owner_status or "")
    return template.format(where=country_name(country)) if template and country else ""


def eligibility_state(visa: str, owner_status: str, *, silent_ok: bool = False, refused: bool = False) -> str:
    """Owner facts decide eligibility. The posting's visa verdict can only close or open a route.
    `silent_ok` (config/eligibility.yaml apply_when_posting_silent, a recorded status only): a posting that says
    nothing about visas is one to apply to while asking about sponsorship (sponsor_ask), unless it rules
    sponsorship out (`refused`)."""
    if (visa or "").upper() == "CLOSED":
        return "closed"
    if owner_status == "confirmed_right_to_work":
        return "eligible"
    if owner_status == "needs_sponsorship" and (visa or "").upper() == "OPEN":
        return "route_open"
    if owner_status == "needs_sponsorship" and silent_ok and not refused:
        return "sponsor_ask"
    return "unconfirmed"


def refusals(rules: "Rules", visa_reason: str) -> list[str]:
    """Negative sponsorship phrases (config/visa_rules.yaml signals) among the quotes the visa engine kept from the
    full posting. The published description is cut, so the engine's quotes are what is kept."""
    quotes = re.findall(r'"([^"]+)"', visa_reason or "")
    return rules.visa_signals.find(" . ".join(quotes)).negative if quotes else []


def pick_project(rules: Rules, matched: set[str]) -> tuple[str, str, list[str]]:
    """The one evidence item that covers the most matched groups; ties go to the earlier item in config."""
    best, best_n = None, 0
    for item in rules.portfolio:
        if item.get("evidence_type") == "unverified":
            continue  # listed in the brief only: may be shown as a gap, never as a claim
        n = len(matched & set(item.get("covers") or []))
        if n > best_n:
            best, best_n = item, n
    evidence = [f"{i['name']} [{i.get('evidence_type', 'unverified')}]" for i in rules.portfolio
                if matched & set(i.get("covers") or [])]
    if not best:
        return "", "", evidence
    return best["name"], best.get("claim_limit", ""), evidence


def assess(job: dict, rules: Rules, owner_status: str, today: str = "", *, assumed: bool = False) -> Assessment:
    """Classify one job. `job` is a dict from site_jobs.jsonl (see collect/publish.py).
    `assumed` says `owner_status` is the configured assumption for an unknown market, not a confirmed fact."""
    text = f"{job.get('title') or ''}\n{job.get('description') or ''}"
    score, hits = rules.score(text)
    # The pipeline scored the stored text, which is longer than the published copy (cut at 1,500 characters).
    # That score chose the job for the site, so it is the one score used everywhere; the cut copy only explains it.
    stored = round(float(job.get("fit_score") or 0), 4)
    from_stored = stored > score
    score = max(score, stored)
    tech = len(rules.tech_re.findall(text))
    title = job.get("title") or ""
    cold_title = rules.cold_re.findall(title)
    other = rules.other_re.findall(title)
    tech_title = rules.tech_title_re.findall(title)
    cold_desc = sorted({c.lower() for c in rules.cold_re.findall(job.get("description") or "")} - {c.lower() for c in cold_title})
    visa = (job.get("visa") or "").upper()
    refused = refusals(rules, job.get("visa_reason") or "")
    elig = eligibility_state(visa, owner_status, silent_ok=rules.apply_silent and not assumed, refused=bool(refused))
    answer = "" if assumed else work_answer(job.get("country") or "", owner_status)
    matched = set(hits)
    project, limit, evidence = pick_project(rules, matched)
    uncovered = sorted(g for g in matched if not any(g in (i.get("covers") or []) for i in rules.portfolio))

    from jobcopilot.enrich.requirements import title_languages
    from jobcopilot.enrich.seniority import seniority_from_title
    from jobcopilot.match import families
    fr = families.rules()
    fam = families.classify(title, job.get("description") or "", seniority=job.get("seniority") or "",
                            years=job.get("years_asked"), r=fr)
    kind, named = families.apply_kind(title, fam, fr)
    langs = job.get("languages_required") or []
    # Read from the title here too: a job published by an earlier run carries what that run knew.
    no_language = rules.s0.missing_language([*title_languages(title), *langs])
    student = rules.s0.internships and seniority_from_title(title) == "intern"

    a = Assessment(job_id=job.get("id", ""), klass=REVIEW, desired_score=score, groups=hits,
                   tech_hits=tech, eligibility=elig, evidence=evidence, project=project, claim_limit=limit)
    a.target = kind == "target"
    a.reasons.append(f"desired-work score {score:.2f} ({', '.join(sorted(matched)) or 'no group matched'}{'; scored on the longer stored text' if from_stored else ''})")
    if uncovered:
        a.gaps.append("posting asks for " + ", ".join(uncovered) + "; no evidence item covers it yet")
    years = job.get("years_asked")
    if years:
        if int(years) > 15:
            a.questions.append(f"posting shows {years} years asked; that looks like a parsing error, check the posting")
        else:
            a.gaps.append(f"asks {years} years (soft requirement, never blocks; your years in this area are not in the profile)")
    if (job.get("seniority") or "") in ("senior", "executive"):
        a.gaps.append(f"title level reads {job['seniority']} (soft, never blocks; you are early-career)")
    if langs:
        a.gaps.append("languages named: " + ", ".join(str(x) for x in langs) + " (check your level)")
    if job.get("knockout_question"):
        a.questions.append("form asks a knockout question: " + str(job["knockout_question"])[:200])

    if visa == "CLOSED":
        a.klass = SKIP
        a.reasons.append("posting closes the visa route (visa CLOSED)")
    elif cold_title:
        a.klass = SKIP
        a.reasons.append("cold-sales role in the title: " + ", ".join(sorted({c.lower() for c in cold_title})))
    elif other:
        a.klass = SKIP
        a.reasons.append("title is another profession: " + ", ".join(sorted({o.lower() for o in other})))
    elif no_language:
        a.klass = SKIP
        a.reasons.append(f"language: {no_language}")
    elif student:
        a.klass = SKIP
        a.reasons.append("student or trainee job in the title")
    elif score < rules.low:
        a.klass = SKIP
        a.reasons.append(f"score below {rules.low}: few of your desired responsibilities in the posting")
    elif tech_title:
        a.klass = STRETCH
        a.reasons.append("title names research or device engineering: " + ", ".join(sorted({t.lower() for t in tech_title})))
    elif tech >= rules.tech_min:
        a.klass = STRETCH
        a.reasons.append(f"technical core: {tech} build or infrastructure terms; worth a look, not an application")
    elif fam.primary == families.OUT:
        a.klass = SKIP
        a.reasons.append("title is outside your role families: " + fam.reason)
    elif (fam.primary == families.NONE and not kind and named != "specialist" and score < rules.apply_min
          and not families.names_role(title, fr)):
        a.klass = SKIP
        a.reasons.append("neither the title nor the duties name one of your role families, and few of your desired "
                         "responsibilities are in the posting")
    elif elig == "unconfirmed":
        a.klass = REVIEW
        where = job.get("country") or "this country"
        if refused:
            a.questions.append("the posting rules out sponsorship (" + ", ".join(f'"{q}"' for q in refused)
                               + "): apply only if that does not exclude you")
        elif assumed:
            a.questions.append(f"no open visa route found for this posting; confirm your right to work in {where} "
                               "or ask the employer about sponsorship before applying")
        elif work_answer(job.get("country") or "", owner_status):
            a.questions.append("no visa route shown in this posting: ask the employer about sponsorship; your "
                               "right-to-work answer is recorded (config/eligibility.yaml)")
        else:
            a.questions.append(f"confirm your right to work in {where} (config/eligibility.yaml)")
    elif job.get("knockout_question") and not answer:   # a recorded answer answers the knockout question
        a.klass = REVIEW
    elif not kind:
        a.klass = REVIEW
        a.reasons.append("the title names a specialist product or field no evidence item covers" if named == "specialist" else
                         "the title does not name one of your target roles; only words in the posting match")
    elif score >= (fr.target_min if kind == "target" and fr.target_min else rules.apply_min):
        a.klass = APPLY_NOW
        if named:
            a.reasons.append(f"target role (title: {named})")
    else:
        a.klass = REVIEW
        a.reasons.append(f"match below the APPLY NOW line ({rules.apply_min}): read the posting before deciding")
    a.level, why_level = fam.level, fam.level_reason
    # An entry-level role whose title names the owner's first family (role_families.yaml entry_level_apply_family)
    # needs only the REVIEW line: the published description is cut at 1,500 characters, and a company introduction
    # can leave too little of the duties to clear the APPLY NOW line (a real posting, 8 Dec 2026).
    first = fr.entry_level_apply_family
    a.first_target = bool(first and fam.primary == first and fam.title_hits.get(first) and a.level == "early-career")
    if (a.first_target and a.klass == REVIEW
            and elig in ("eligible", "route_open", "sponsor_ask") and (answer or not job.get("knockout_question"))
            and score >= rules.review_min):
        a.klass = APPLY_NOW
        a.reasons = [r for r in a.reasons if not r.startswith("match below the APPLY NOW line")]
        a.reasons.append(f"entry-level {first} role (title: {', '.join(fam.title_hits[first])}): the REVIEW line "
                         f"({rules.review_min}) is enough")
    from jobcopilot.enrich.requirements import coding_asked
    # Published by a run before 30 Dec 2026: read from the cut copy. Newer runs read the whole posting.
    a.coding = int(job["coding_asked"] or 0) if "coding_asked" in job else coding_asked(job.get("description") or "")
    if a.coding >= CODING_HEAVY and a.klass != SKIP:
        a.questions.append("the posting asks for hands-on software engineering: check it is work you want")
    if a.level == "senior" and a.klass == APPLY_NOW:   # soft: the job stays on the list, a human decides
        a.klass = REVIEW
        a.reasons.append(f"level reads senior ({why_level}): soft, never blocks; read the posting before applying")
    elif a.level == "early-career" and a.klass != SKIP:
        a.reasons.append(f"level reads early-career ({why_level})")
    if a.klass == APPLY_NOW and (job.get("country") or "") in rules.apart and elig not in ("eligible", "route_open"):
        a.klass = REVIEW
        a.reasons.append("market kept apart (config/preferences.yaml separate_markets): no visa route, so not APPLY NOW")
    if a.klass == APPLY_NOW and job.get("ai_verdict") == "no":   # one label, not two that contradict each other
        a.klass = REVIEW
        a.questions.append("the AI triage read a hard requirement you do not meet: check it before applying")
        a.reasons.append("AI triage says no, so not APPLY NOW")
    posting = (job.get("language") or "").lower()
    below = rules.s0.below_level([*langs, *([f"{posting}:professional"] if posting else [])])
    if below:
        a.questions.append(f"language: {below}" + (" (the posting is written in it)" if below.startswith(posting or "?") else ""))
        if a.klass == APPLY_NOW:
            a.klass = REVIEW
            a.reasons.append("language to check first, so not APPLY NOW")
    if cold_desc and a.klass != SKIP:
        a.questions.append("description mentions " + ", ".join(cold_desc) + "; check whether the job is outbound or consultative")
    if a.klass == REVIEW and elig == "unconfirmed":
        a.reasons.append("eligibility not confirmed for this market")
    if elig == "sponsor_ask":
        a.questions.append("the posting says nothing about visas: apply, and ask the employer about sponsorship")
        a.reasons.append("posting silent on visas: applied to by your choice (config/eligibility.yaml "
                         "apply_when_posting_silent)")
    if elig == "route_open":
        a.reasons.append("visa engine found an open route (visa OPEN)"
                         + ("; assumed that you need one, not confirmed in config/eligibility.yaml" if assumed else ""))
    a.work_answer = answer
    a.posting_refuses = bool(refused)
    return a
