"""Primary job family per vacancy (slice F.1, ARCHITECTURE M17). Shadow mode: nothing here changes what is
dropped, published or shown; `jobcopilot families` reports what it would do.

Every phrase and rule lives in config/role_families.yaml. Rules only, no AI call.
The result keeps the dimensions apart: the family, its evidence, AI intensity and level evidence. Work
eligibility and the final recommendation stay where they are (shortlist/rules.py).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from functools import lru_cache

REVIEW = "REVIEW"   # relevant evidence, but no family wins clearly: a human decides
OUT = "OUT"         # an exclude rule matched; the reason says which
NONE = "NONE"       # no evidence for any family


def normalise(text: str) -> str:
    """Lower case; "&" as "and"; every character other than letters, digits, "/" and "+" as a space."""
    t = (text or "").lower().replace("&", " and ")
    return " " + re.sub(r"[^\w/+]+|_", " ", t).strip() + " "


def _phrase_re(phrases) -> list[tuple[str, str]]:
    """(phrase as written, its normalised words). A phrase matches when its words appear in a row in the
    normalised text: the same whole-word match a boundary regex would give, as a set lookup (slice F.2:
    one regex per phrase classified 230 jobs/s, too slow for every S0-pass job in the pipeline)."""
    out = []
    for p in phrases or []:
        norm = " ".join(normalise(str(p)).split())
        if norm:
            out.append((str(p), norm))
    return out


def found_phrases(norm: str, index: dict[str, list[str]]) -> set[str]:
    """The phrases of `index` (first word -> normalised phrases) whose words appear in a row in a normalised
    text. Only phrases whose first word is in the text are checked, by a substring search over the words joined
    by single spaces: building every word run was too slow on CI (save stage 739 s for 350,000 synthetic jobs)."""
    words = norm.split()
    present = set(words).intersection(index)
    if not present:
        return set()
    joined = " " + " ".join(words) + " "
    return {n for w in present for n in index[w] if n == w or f" {n} " in joined}


@dataclass
class Rules:
    title_weight: int
    duty_cap: int
    duty_min: int
    families: dict[str, dict]
    exclude: list[tuple[str, list]]
    ai: list
    early_titles: list
    early_max_years: int
    senior_min_years: int
    senior_titles: list = field(default_factory=list)
    early_phrases: list = field(default_factory=list)     # posting wording that reads early-career
    senior_phrases: list = field(default_factory=list)    # posting wording that reads senior
    index: dict = field(default_factory=dict)   # first word -> normalised phrases, for found_phrases()
    description_chars: int = 0        # posting characters read; 0 = all
    entry_level_apply_family: str = ""  # an early-career role of this family needs only the REVIEW line
    target_families: tuple = ()       # apply_gate: kinds of role that reach APPLY NOW at any level but senior
    target_min: float = 0.0           # the score a clear title of a target family needs
    weak_titles: set = field(default_factory=set)      # title phrases that are not enough alone
    specialist: list = field(default_factory=list)     # products that need a specialist
    less_certain: set = field(default_factory=set)     # target-family titles that count only as "related"
    also: list = field(default_factory=list)           # titles that count as "related" whatever the duties say
    ai_min: int = 1                                    # AI phrases that count as "the posting names AI work"

    @classmethod
    def from_config(cls, raw: dict) -> "Rules":
        fams = {}
        for code, f in (raw.get("families") or {}).items():
            fams[str(code)] = {"name": f.get("name", ""), "titles": _phrase_re(f.get("title_phrases")),
                               "ambiguous": _phrase_re(f.get("ambiguous_titles")), "duties": _phrase_re(f.get("duty_phrases")),
                               "priority": _phrase_re(f.get("priority_title_phrases"))}
        lv = raw.get("levels") or {}
        r = cls(int(raw.get("title_weight", 3)), int(raw.get("duty_cap", 6)), int(raw.get("duty_min", 3)), fams,
                   [(e.get("reason", ""), _phrase_re(e.get("title_phrases"))) for e in raw.get("exclude") or []],
                   _phrase_re(raw.get("ai_phrases")), _phrase_re(lv.get("early_career_titles")),
                   int(lv.get("early_career_max_years", 2)), int(lv.get("senior_min_years", 5)))
        r.senior_titles = _phrase_re(lv.get("senior_titles"))
        r.early_phrases = _phrase_re(lv.get("early_career_phrases"))
        r.senior_phrases = _phrase_re(lv.get("senior_phrases"))
        groups = [r.ai, r.early_titles, r.senior_titles, r.early_phrases, r.senior_phrases, *(pats for _, pats in r.exclude),
                  *(f[k] for f in fams.values() for k in ("titles", "ambiguous", "duties", "priority"))]
        r.description_chars = int(raw.get("description_chars", 0) or 0)
        r.entry_level_apply_family = str(raw.get("entry_level_apply_family") or "")
        gate = raw.get("apply_gate") or {}
        r.target_families = tuple(str(f) for f in gate.get("target_families") or ())
        r.target_min = float(gate.get("target_min", 0) or 0)
        r.weak_titles = {n for _, n in _phrase_re(gate.get("not_enough_alone"))}
        r.specialist = _phrase_re(gate.get("specialist_titles"))
        r.less_certain = {n for _, n in _phrase_re(gate.get("less_certain"))}
        r.also = _phrase_re(gate.get("also"))
        r.ai_min = int(gate.get("ai_phrases_min", 1) or 1)
        for n in {n for pats in groups for _, n in pats}:
            r.index.setdefault(n.split()[0], []).append(n)
        return r


@lru_cache(maxsize=1)
def rules() -> Rules:
    from jobcopilot import config
    return Rules.from_config(config.role_families())


@dataclass
class Family:
    primary: str                      # F1..F9, REVIEW, OUT or NONE
    reason: str                       # why, in plain words
    scores: dict[str, int] = field(default_factory=dict)
    title_hits: dict[str, list[str]] = field(default_factory=dict)
    duty_hits: dict[str, list[str]] = field(default_factory=dict)
    ai_intensity: int = 0             # distinct AI phrases in title and posting; never decides the family
    level: str = "unstated"           # early-career | senior | unstated (no "Senior" is not evidence of junior)
    level_reason: str = ""

    def to_dict(self) -> dict:
        return {"primary": self.primary, "reason": self.reason, "scores": self.scores, "title_hits": self.title_hits,
                "duty_hits": self.duty_hits, "ai_intensity": self.ai_intensity, "level": self.level,
                "level_reason": self.level_reason}


def _hits(pats, found: set[str]) -> list[str]:
    return [p for p, n in pats if n in found]


def level_of(title_norm: str, seniority: str, years, r: Rules, posting: set[str] = frozenset()) -> tuple[str, str]:
    """Level evidence in order: the title, the years asked, then the posting's wording (`posting`: the phrases
    found in the description). The wording decides only when one side has more hits than the other."""
    if seniority in ("senior", "executive"):
        return "senior", f"title reads {seniority}"
    in_title = found_phrases(title_norm, r.index)
    senior_words = _hits(r.senior_titles, in_title)
    if senior_words:
        return "senior", "title says " + ", ".join(senior_words)
    try:
        y = int(years) if years not in (None, "") else None
    except (TypeError, ValueError):
        y = None
    if y is not None and 0 < y <= 15 and y >= r.senior_min_years:
        return "senior", f"asks {y} years"
    if seniority in ("junior", "intern"):
        return "early-career", f"title reads {seniority}"
    words = _hits(r.early_titles, in_title)
    if words:
        return "early-career", "title says " + ", ".join(words)
    if y is not None and 0 < y <= r.early_max_years:
        return "early-career", f"asks {y} years"
    early, senior = _hits(r.early_phrases, posting), _hits(r.senior_phrases, posting)
    if len(senior) > len(early):
        return "senior", "posting says " + ", ".join(senior[:3])
    if len(early) > len(senior):
        return "early-career", "posting says " + ", ".join(early[:3])
    return "unstated", "no level evidence in the title, the years asked or the posting"


def level_of_job(job: dict, r: Rules | None = None) -> tuple[str, str]:
    """Level of a published job (a site_jobs.jsonl row): title, seniority, years asked and description."""
    r = r or rules()
    text = job.get("description") or ""
    text = text[:r.description_chars] if r.description_chars else text
    return level_of(normalise(job.get("title") or ""), job.get("seniority") or "", job.get("years_asked"), r,
                    found_phrases(normalise(text), r.index))


class Memo:
    """Primary family per posting text within one run (slice F.2): a repost or a job on several boards is
    classified once. Keyed by an 8-byte hash, so the texts themselves are not kept in memory."""

    def __init__(self, r: Rules | None = None):
        self.r = r or rules()
        self.seen: dict[bytes, str] = {}
        self.repeats = 0

    def primary(self, title: str, description: str = "", *, seniority: str = "", years=None) -> str:
        n = self.r.description_chars
        text = description[:n] if n else description
        key = hashlib.blake2b(f"{title}\0{seniority}\0{years}\0{text}".encode("utf-8"), digest_size=8).digest()
        if key in self.seen:
            self.repeats += 1
            return self.seen[key]
        out = self.seen[key] = classify(title, text, seniority=seniority, years=years, r=self.r).primary
        return out


def names_role(title: str, r: Rules) -> bool:
    """Whether the title holds an ambiguous title of a family ("customer success manager"), needing no duty beside it:
    a posting cut short must not cost such a job its place on the REVIEW list. Titles too general alone do not count."""
    t = normalise(title)
    return any(f" {n} " in t for f in r.families.values() for _, n in f["ambiguous"] if n not in r.weak_titles)


def apply_kind(title: str, fam: Family, r: Rules) -> tuple[str, str]:
    """Whether the title names a kind of role that may reach APPLY NOW (role_families.yaml apply_gate), and the title
    words that say so: "target" (a clear title of a target family), "related" (a target family's less certain title, or
    another family at early-career level or with AI work in the posting), or "" (no: the posting's words alone never
    decide). Without an apply_gate every role is "related"."""
    if not r.target_families:
        return "related", ""
    t = normalise(title)
    if any(f" {n} " in t for _, n in r.specialist):
        return "", "specialist"
    clear = {n for f in r.target_families for _, n in r.families[f]["titles"] + r.families[f]["priority"]}
    clear -= r.less_certain
    open_level = fam.level == "early-career" or fam.ai_intensity >= r.ai_min
    related = ", ".join(p for p, n in r.also if f" {n} " in t) if open_level and fam.primary != OUT else ""
    for code, hits in fam.title_hits.items():
        good = [h for h in hits if " ".join(normalise(h).split()) not in r.weak_titles]
        if not good:
            continue
        if code in r.target_families:
            named = [h for h in good if " ".join(normalise(h).split()) in clear]
            if named:
                return "target", ", ".join(named)
            related = related or ", ".join(good)
        elif open_level:
            related = related or ", ".join(good)
    return ("related", related) if related else ("", "")


def classify(title: str, description: str = "", *, seniority: str = "", years=None, r: Rules | None = None) -> Family:
    r = r or rules()
    t = normalise(title)
    tg = found_phrases(t, r.index)
    text = description[:r.description_chars] if r.description_chars else description
    tp = found_phrases(normalise(text), r.index)        # the posting alone
    td = tg | tp                                        # title and posting; a phrase never spans the two
    ai = len(set(_hits(r.ai, td)))
    level, why_level = level_of(t, seniority or "", years, r, tp)
    for reason, pats in r.exclude:
        hit = _hits(pats, tg)
        if hit:
            return Family(OUT, f"{reason} (title: {', '.join(hit)})", ai_intensity=ai, level=level, level_reason=why_level)
    scores, th, dh = {}, {}, {}
    for code, f in r.families.items():
        duties = _hits(f["duties"], td)
        priority = _hits(f["priority"], tg)
        titles = _hits(f["titles"], tg) + priority
        titles += [a for a in _hits(f["ambiguous"], tg) if duties and a not in titles]
        score = (r.title_weight if titles else 0) + min(len(duties), r.duty_cap)
        if priority:
            score += r.duty_cap + 1  # explicit specialisation wins over general-title duty overlap
        if score:
            scores[code], th[code], dh[code] = score, titles, duties
    fam = Family(NONE, "no title or duty evidence for any family", scores, th, dh, ai, level, why_level)
    if not scores:
        return fam
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    top, best = ranked[0]
    second = ranked[1][1] if len(ranked) > 1 else 0
    strong = bool(th[top]) or len(dh[top]) >= r.duty_min
    if best > second and strong:
        basis = (f"title: {', '.join(th[top])}; " if th[top] else "") + f"{len(dh[top])} duty phrases"
        fam.primary, fam.reason = top, f"{r.families[top]['name']} ({basis})"
    else:
        tied = [c for c, s in ranked if s == best]
        if any(th[c] or len(dh[c]) >= r.duty_min for c in tied):
            # real evidence, split between families: a human decides
            fam.primary, fam.reason = REVIEW, "tie between " + ", ".join(tied)
        else:
            # a word or two of general duty language is not evidence of a family
            fam.reason = (f"weak evidence only: no title phrase and under {r.duty_min} duty phrases for "
                          + ", ".join(tied))
    return fam
