"""Layers 1 and 2: route math from config/visa_rules.yaml and the employer licence from the registry.

A rule older than STALE_AFTER_DAYS, or with no check date, never yields OPEN or CLOSED: its
threshold may have moved. A job with no stated salary is CHECK, never CLOSED. A figure below
enrich's ANNUAL_FLOOR is read as a benefit or budget the salary parser caught ("annual L&D budget
of EUR 2,000"), not pay, and is ignored.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from jobcopilot.enrich.salary import ANNUAL_FLOOR
from jobcopilot.models import Company, Job, Visa

STALE_AFTER_DAYS = 90

# Countries whose sponsor register is matched into the registry, and the Company flag it sets.
REGISTER_FLAGS = {"GB": ("sponsor_uk", "UK register of licensed sponsors"),
                  "NL": ("sponsor_nl", "IND register of recognised sponsors")}


@dataclass
class Route:
    country: str
    name: str
    threshold_eur_year: float | None
    employer_licence_required: bool
    source: str
    checked_on: str
    status: str

    @classmethod
    def from_rule(cls, rule: dict) -> "Route":
        threshold = rule.get("threshold_eur_year")
        return cls(
            country=str(rule["country"]).upper(),
            name=str(rule.get("route") or ""),
            threshold_eur_year=float(threshold) if threshold is not None else None,
            employer_licence_required=bool(rule.get("employer_licence_required")),
            source=str(rule.get("source") or ""),
            checked_on=str(rule.get("checked_on") or ""),
            status=str(rule.get("status") or ""),
        )

    def age_days(self, today: date) -> int | None:
        try:
            return (today - date.fromisoformat(self.checked_on)).days
        except ValueError:
            return None

    def is_stale(self, today: date) -> bool:
        age = self.age_days(today)
        return age is None or age > STALE_AFTER_DAYS


def routes_by_country(rules: list[dict]) -> dict[str, list[Route]]:
    out: dict[str, list[Route]] = {}
    for rule in rules:
        route = Route.from_rule(rule)
        out.setdefault(route.country, []).append(route)
    return out


def salary_range_eur(job: Job) -> tuple[float, float] | None:
    """EUR/year range of the stated salary. enrich stores the midpoint in salary_eur_year; the
    range ends are scaled by the same factor (period and FX rate)."""
    if job.salary_eur_year is None:
        return None
    lo, hi = job.salary_min, job.salary_max
    if lo is None or hi is None or lo + hi <= 0:
        return job.salary_eur_year, job.salary_eur_year
    factor = job.salary_eur_year / ((lo + hi) / 2)
    return lo * factor, hi * factor


def _eur(x: float) -> str:
    return f"EUR {x:,.0f}"


def salary_finding(job: Job, route: Route, today: date) -> tuple[Visa, str]:
    """Layer 1 for one route: is the route possible at this salary?"""
    if route.threshold_eur_year is None:
        return Visa.CHECK, "salary threshold not sourced yet in visa_rules.yaml"
    if route.is_stale(today):
        when = route.checked_on or "never"
        return Visa.CHECK, (f"threshold {_eur(route.threshold_eur_year)} is stale (checked {when}, "
                            f"over {STALE_AFTER_DAYS} days): recheck {route.source or 'the official source'}")
    threshold = route.threshold_eur_year
    rng = salary_range_eur(job)
    if rng is None:
        return Visa.CHECK, f"salary not stated; threshold {_eur(threshold)}"
    lo, hi = rng
    if hi < ANNUAL_FLOOR:
        return Visa.CHECK, (f"salary figure {_eur(hi)}/yr ignored (below {_eur(ANNUAL_FLOOR)}, likely a benefit "
                            f"or budget); threshold {_eur(threshold)}")
    stated = _eur(lo) if round(lo) == round(hi) else f"{_eur(lo)}-{hi:,.0f}"
    if hi < threshold:
        return Visa.CLOSED, f"salary {stated}/yr below threshold {_eur(threshold)}"
    if lo >= threshold:
        return Visa.OPEN, f"salary {stated}/yr meets threshold {_eur(threshold)}"
    return Visa.CHECK, f"salary {stated}/yr straddles threshold {_eur(threshold)}"


def licence_finding(route: Route, company: Company | None) -> tuple[Visa, str] | None:
    """Layer 2: None when the route needs no employer licence. A missing match is CHECK, not
    CLOSED: register names are fuzzy-matched, so a miss is not proof the employer is unlicensed."""
    if not route.employer_licence_required:
        return None
    flag = REGISTER_FLAGS.get(route.country)
    if flag is None:
        return Visa.CHECK, f"employer licence required; no register loaded for {route.country}"
    attr, register = flag
    if company is None:
        return Visa.CHECK, f"employer licence required; employer not in the registry to match the {register}"
    if getattr(company, attr):
        return Visa.OPEN, f"employer on the {register}"
    return Visa.CHECK, f"employer licence required; employer not matched on the {register}"
