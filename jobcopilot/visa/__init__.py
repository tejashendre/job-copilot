"""M4 visa engine, layers 1 to 3: route and salary threshold, employer licence, posting signals.

Verdict per job: OPEN, CHECK or CLOSED, with a reason that names every layer's finding.
Each route in the job's country is judged on salary (layer 1) and licence (layer 2), the best
route wins, then posting signals (layer 3) can only lower OPEN to CHECK. CLOSED comes from one
place only: a stated salary below a fresh threshold. Missing salary, missing rule, stale rule,
unmatched licence and negative posting text all give CHECK. Work status is never asserted.
"""

from __future__ import annotations

from datetime import date

from jobcopilot import config
from jobcopilot.models import Company, Job, Visa
from jobcopilot.visa.routes import Route, licence_finding, routes_by_country, salary_finding
from jobcopilot.visa.signals import SignalMatcher, Signals

_RANK = {Visa.CLOSED: 0, Visa.CHECK: 1, Visa.OPEN: 2}


class VisaEngine:
    def __init__(self, rules: list[dict] | None = None, signals: dict[str, list[str]] | None = None,
                 today: date | None = None):
        self.routes = routes_by_country(config.visa_rules() if rules is None else rules)
        self.matcher = SignalMatcher(config.visa_signals() if signals is None else signals)
        self.today = today or date.today()

    def posting_signals(self, job: Job) -> dict:
        """Layer 3 phrases of the job's text as plain data, for the enrichment cache: a stored job keeps only
        the first part of its text (slice 4.5), so its phrases are found once, on the full fetch."""
        sig = self.matcher.find(f"{job.title}\n{job.description}")
        return {"positive": sig.positive, "negative": sig.negative}

    def assess(self, job: Job, company: Company | None = None, signals: dict | None = None) -> tuple[Visa, str]:
        """`signals`: posting_signals() of the job's full text, when the job holds only part of it."""
        country = (job.country or "").upper()
        if not country:
            verdict, notes = Visa.CHECK, ["country unknown"]
        elif country not in self.routes:
            verdict, notes = Visa.CHECK, [f"{country}: no route in visa_rules.yaml"]
        else:
            verdict, notes = max((self._route(job, r, company) for r in self.routes[country]),
                                 key=lambda vn: _RANK[vn[0]])

        sig = Signals(**signals) if signals is not None else self.matcher.find(f"{job.title}\n{job.description}")
        if sig.negative:
            notes.append("posting says " + ", ".join(f'"{q}"' for q in sig.negative))
            if verdict is Visa.OPEN:
                verdict = Visa.CHECK
        if sig.positive:
            notes.append("posting says " + ", ".join(f'"{q}"' for q in sig.positive))
        return verdict, "; ".join(notes)

    def _route(self, job: Job, route: Route, company: Company | None) -> tuple[Visa, list[str]]:
        verdict, note = salary_finding(job, route, self.today)
        notes = [f"{route.country} {route.name}: {note}"]
        lic = licence_finding(route, company)
        if lic is not None:
            notes.append(lic[1])
            if _RANK[lic[0]] < _RANK[verdict]:
                verdict = lic[0]
        return verdict, notes

    def apply(self, job: Job, company: Company | None = None, signals: dict | None = None) -> Job:
        """Set job.visa and job.visa_reason in place and return the job."""
        verdict, reason = self.assess(job, company, signals)
        job.visa, job.visa_reason = verdict.value, reason
        return job

    def apply_all(self, jobs: list[Job], companies: list[Company]) -> list[Job]:
        """Match each job to its registry company by slug (`ats:board`); feed jobs have none."""
        by_slug = by_company_slug(companies)
        for job in jobs:
            self.apply(job, by_slug.get(f"{job.ats}:{job.board}".lower()))
        return jobs

    def signals_id(self) -> str:
        """The phrases in use, for the enrichment cache context: changing them finds phrases again."""
        return repr([[p.pattern for p, _ in self.matcher.positive], [p.pattern for p, _ in self.matcher.negative]])


def by_company_slug(companies: list[Company]) -> dict[str, Company]:
    return {c.slug.lower(): c for c in companies}
