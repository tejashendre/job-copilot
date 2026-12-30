"""Slice 1.8: visa engine layers 1-3. Pure functions, no network."""

import re
from datetime import date

import pytest

from jobcopilot import config
from jobcopilot.models import Company, Job, Visa, job_id
from jobcopilot.visa import VisaEngine
from jobcopilot.visa.signals import SignalMatcher

TODAY = date(2026, 10, 13)
RULES = [
    {"country": "FR", "route": "Talent", "threshold_eur_year": 40000, "employer_licence_required": False,
     "source": "decree", "checked_on": "2026-09-01", "status": "verified"},
    {"country": "NL", "route": "HSM", "threshold_eur_year": 37464, "employer_licence_required": True,
     "source": "IND", "checked_on": "2026-09-01", "status": "verified"},
    {"country": "DE", "route": "Blue Card", "threshold_eur_year": 45000, "employer_licence_required": False,
     "source": "BAMF", "checked_on": "2026-06-01", "status": "verify"},   # 134 days old: stale
    {"country": "GB", "route": "Skilled Worker", "threshold_eur_year": None, "employer_licence_required": True,
     "source": "", "checked_on": "", "status": "unverified"},
    {"country": "ES", "route": "Route A", "threshold_eur_year": 60000, "employer_licence_required": False,
     "source": "x", "checked_on": "2026-09-01", "status": "verified"},
    {"country": "ES", "route": "Route B", "threshold_eur_year": 30000, "employer_licence_required": False,
     "source": "y", "checked_on": "2026-09-01", "status": "verified"},
]


@pytest.fixture(scope="module")
def engine():
    return VisaEngine(rules=RULES, signals=config.visa_signals(), today=TODAY)


def make_job(country="FR", description="", lo=None, hi=None, eur=None, title="Analyst", ats="lever", board="acme"):
    return Job(id=job_id(ats, board, "1"), ats=ats, board=board, external_id="1", company="Acme",
               title=title, url="https://example.com/1", country=country, description=description,
               salary_min=lo, salary_max=hi, salary_eur_year=eur)


def company(**flags):
    return Company(slug="lever:acme", name="Acme", ats="lever", board="acme", **flags)


# ---- layer 1: route and threshold -----------------------------------------------------------
@pytest.mark.parametrize("country,lo,hi,eur,expected,fragment", [
    ("FR", 45000, 50000, 47500, Visa.OPEN, "meets threshold EUR 40,000"),
    ("FR", 30000, 35000, 32500, Visa.CLOSED, "below threshold EUR 40,000"),
    ("FR", 35000, 45000, 40000, Visa.CHECK, "straddles"),
    ("FR", 3500, 3500, 42000, Visa.OPEN, "EUR 42,000/yr"),          # monthly figure, EUR/yr from enrich
    ("FR", None, None, None, Visa.CHECK, "salary not stated"),
    ("FR", 1200, 1400, 15600, Visa.CLOSED, "below threshold"),      # internship stipend per month
    ("FR", 2000, 2000, 2000, Visa.CHECK, "ignored"),                # "annual L&D budget of EUR 2,000"
    ("FR", 1, 1, 1, Visa.CHECK, "ignored"),                         # "budget (EUR 1M-3M/year)"
    ("DE", 60000, 70000, 65000, Visa.CHECK, "stale"),               # never OPEN on a stale rule
    ("DE", 20000, 25000, 22500, Visa.CHECK, "stale"),               # never CLOSED on a stale rule
    ("GB", 90000, 90000, 108000, Visa.CHECK, "threshold not sourced"),
    ("US", 90000, 90000, 72000, Visa.CHECK, "US: no route"),
    ("", 90000, 90000, 90000, Visa.CHECK, "country unknown"),
    ("ES", 40000, 40000, 40000, Visa.OPEN, "ES Route B"),           # best of two routes wins
])
def test_route_and_threshold(engine, country, lo, hi, eur, expected, fragment):
    verdict, reason = engine.assess(make_job(country, lo=lo, hi=hi, eur=eur))
    assert verdict is expected, reason
    assert fragment in reason


def test_missing_salary_is_never_closed(engine):
    for country in ("FR", "NL", "DE", "GB", "ES", "US", ""):
        verdict, _ = engine.assess(make_job(country), company())
        assert verdict is not Visa.CLOSED


def test_rule_without_check_date_is_stale():
    rules = [dict(RULES[0], checked_on="")]
    verdict, reason = VisaEngine(rules=rules, signals={}, today=TODAY).assess(make_job(lo=50000, hi=50000, eur=50000))
    assert verdict is Visa.CHECK and "checked never" in reason


def test_rule_turns_stale_after_90_days():
    job = make_job(lo=50000, hi=50000, eur=50000)
    assert VisaEngine(rules=RULES, signals={}, today=date(2026, 11, 30)).assess(job)[0] is Visa.OPEN   # 90 days
    assert VisaEngine(rules=RULES, signals={}, today=date(2026, 12, 1)).assess(job)[0] is Visa.CHECK   # 91 days


# ---- layer 2: employer licence -------------------------------------------------------------
@pytest.mark.parametrize("comp,expected,fragment", [
    (company(sponsor_nl=True), Visa.OPEN, "employer on the IND register"),
    (company(sponsor_nl=False), Visa.CHECK, "not matched on the IND register"),
    (None, Visa.CHECK, "not in the registry"),
])
def test_licence(engine, comp, expected, fragment):
    verdict, reason = engine.assess(make_job("NL", lo=50000, hi=50000, eur=50000), comp)
    assert verdict is expected, reason
    assert fragment in reason


def test_licence_never_lifts_a_low_salary(engine):
    verdict, _ = engine.assess(make_job("NL", lo=20000, hi=20000, eur=20000), company(sponsor_nl=True))
    assert verdict is Visa.CLOSED


def test_uk_licence_flag_is_reported(engine):
    _, reason = engine.assess(make_job("GB"), company(sponsor_uk=True))
    assert "UK register of licensed sponsors" in reason


# ---- layer 3: posting signals --------------------------------------------------------------
@pytest.mark.parametrize("text,positive,negative", [
    ("We offer visa sponsorship and relocation.", ["offer visa sponsorship"], []),
    ("Visa sponsorship is available for this role.", ["Visa sponsorship is available"], []),
    ("We can sponsor Skilled Worker visas.", ["We can sponsor"], []),
    ("We do not offer visa sponsorship.", [], ["do not offer visa sponsorship"]),
    ("Unfortunately we are unable to sponsor visas.", [], ["unable to sponsor"]),
    ("We can't sponsor work permits for this role.", [], ["can't sponsor"]),
    ("Candidates must have the right to work in the UK.", [], ["must have the right to work"]),
    ("You must be legally authorized to work in the United States.", [], ["must be legally authorized to work"]),
    ("Please note: no visa sponsorship.", [], ["no visa sponsorship"]),
    ("Sponsorship is not available.", [], ["Sponsorship is not available"]),
    ("Must be eligible to work in the EU without sponsorship.", [], ["Must be eligible to work", "without sponsorship"]),
    # French, German, Spanish
    ("Nous proposons un parrainage de visa et une aide au logement.", ["parrainage de visa"], []),
    ("Pas de sponsoring visa possible pour ce poste.", [], ["Pas de sponsoring"]),
    ("Une autorisation de travail valide est requise.", [], ["autorisation de travail valide est requise"]),
    ("Wir bieten Visum-Unterstützung und Umzugshilfe.", ["Visum-Unterstützung"], []),
    ("Leider kein Visum-Sponsoring möglich.", [], ["kein Visum-Sponsoring"]),
    ("Eine gültige Arbeitserlaubnis ist erforderlich.", [], ["Arbeitserlaubnis ist erforderlich"]),
    ("Ofrecemos patrocinio de visa.", ["patrocinio de visa"], []),
    ("Permiso de trabajo vigente es imprescindible.", [], ["Permiso de trabajo vigente es imprescindible"]),
    # nothing about visas
    ("We sponsor a local football club and offer a great team.", [], []),
    ("", [], []),
])
def test_signals(text, positive, negative):
    found = SignalMatcher(config.visa_signals()).find(text)
    assert found.positive == positive
    assert found.negative == negative


def test_negative_text_caps_open_at_check_and_quotes(engine):
    job = make_job(lo=50000, hi=50000, eur=50000, description="Great role. We do not offer visa sponsorship.")
    verdict, reason = engine.assess(job)
    assert verdict is Visa.CHECK
    assert 'posting says "do not offer visa sponsorship"' in reason


def test_negative_text_never_closes_on_its_own(engine):
    job = make_job(description="Candidates must have the right to work in France.")
    assert engine.assess(job)[0] is Visa.CHECK


def test_positive_text_is_quoted_but_never_lifts_missing_salary(engine):
    job = make_job(description="We offer visa sponsorship.")
    verdict, reason = engine.assess(job)
    assert verdict is Visa.CHECK
    assert 'posting says "offer visa sponsorship"' in reason


# ---- outputs and wiring ----------------------------------------------------------------------
def test_apply_all_sets_fields_and_matches_company_by_slug(engine):
    jobs = [make_job("NL", lo=50000, hi=50000, eur=50000, ats="lever", board="Acme"),
            make_job("NL", lo=50000, hi=50000, eur=50000, ats="feed", board="remotive")]
    engine.apply_all(jobs, [company(sponsor_nl=True)])
    assert [j.visa for j in jobs] == ["OPEN", "CHECK"]
    assert all(j.visa_reason for j in jobs)


def test_real_config_loads_and_every_signal_compiles():
    signals = config.visa_signals()
    assert signals["positive"] and signals["negative"]
    for pattern in signals["positive"] + signals["negative"]:
        re.compile(pattern)
    VisaEngine(today=TODAY)  # real visa_rules.yaml parses


def test_reasons_never_contain_an_em_dash(engine):
    for country in ("FR", "NL", "DE", "GB", "US", ""):
        _, reason = engine.assess(make_job(country, description="No visa sponsorship."), company())
        assert "\u2014" not in reason
