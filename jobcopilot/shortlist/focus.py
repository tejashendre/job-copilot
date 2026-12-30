"""Family views on the shortlist (slice F.3, ARCH "Later slices"): filters over the same assessed file.

"Employment Now": any primary family (F1 to F9) or REVIEW, at early-career or unstated level.
"Direct AI Career": F1, plus F2 to F9 whose posting names at least one AI phrase (ai_intensity > 0).
Eligibility is as today: a job whose eligibility is closed is never shown. Fit is not a filter here,
so a job the desired-work score left out (SKIP for fit) can appear; its class badge still says so.
Labels, decisions, evaluations and application records are untouched: this only reads.
"""

from __future__ import annotations

from jobcopilot.match import families as fam
from jobcopilot.shortlist.rules import CLASS_ORDER, LEVEL_ORDER

FOCUS = {"now": "Employment Now", "ai": "Direct AI Career"}
PRIMARY = tuple(f"F{i}" for i in range(1, 10))


def classify(job: dict, r: fam.Rules | None = None) -> fam.Family:
    """The family of one published job, from the same inputs as the collect step uses."""
    return fam.classify(job.get("title") or "", job.get("description") or "", seniority=job.get("seniority") or "",
                        years=job.get("years_asked"), r=r)


def families_of(assessed: list, r: fam.Rules | None = None) -> dict[str, fam.Family]:
    """Job id -> Family for every assessed job, read once per view."""
    r = r or fam.rules()
    return {j.get("id"): classify(j, r) for j, _ in assessed}


def keep(f: fam.Family, focus: str) -> bool:
    if focus == "now":
        return (f.primary in PRIMARY or f.primary == fam.REVIEW) and f.level in ("early-career", "unstated")
    if focus == "ai":
        return f.primary == "F1" or (f.primary in PRIMARY and f.ai_intensity > 0)
    return True


def rows(assessed: list, fams: dict[str, fam.Family], *, focus: str, family: str = "", hidden=frozenset(),
         country: str = "", boost: dict[str, float] | None = None) -> list:
    """(job, assessment, extra locations) for one family view, best first. `family` narrows to one code."""
    from jobcopilot.shortlist.build import _merge_same_role
    boost = boost or {}
    picked = []
    for j, a in assessed:
        f = fams.get(j.get("id"))
        if (f is None or a.eligibility == "closed" or j.get("id") in hidden
                or (country and j.get("country") != country) or (family and f.primary != family) or not keep(f, focus)):
            continue
        picked.append((j, a))
    picked.sort(key=lambda p: (CLASS_ORDER[p[1].klass],
                              focus == "ai" and fams[p[0].get("id")].primary != "F1",
                              LEVEL_ORDER.get(p[1].level, 1),
                              -(p[1].desired_score + boost.get(p[0].get("id"), 0.0))))
    return _merge_same_role(picked)


def label(f: fam.Family, r: fam.Rules | None = None) -> str:
    """"F3 Strategy, ... consulting: <reason>" for one row; NONE and OUT say so plainly."""
    r = r or fam.rules()
    name = (r.families.get(f.primary) or {}).get("name", "")
    head = f"{f.primary} {name}" if name else f.primary
    return f"{head}: {f.reason}" + (f" ({f.level}, {f.ai_intensity} AI phrase{'s' if f.ai_intensity != 1 else ''})"
                                     if f.primary not in (fam.OUT, fam.NONE) else "")
