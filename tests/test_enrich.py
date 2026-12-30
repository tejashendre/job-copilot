"""Table-driven tests for slice 1.7 enrichment: pure functions, no network."""

import csv
import json
from pathlib import Path

import httpx
import pytest
import respx

from jobcopilot.enrich import enrich_job
from jobcopilot.enrich.descriptions import description_from_smartrecruiters, refetch_description
from jobcopilot.enrich.esco import ESCO_VERSION, SkillMatcher
from jobcopilot.enrich.fx import load_rates
from jobcopilot.enrich.language import detect_language
from jobcopilot.enrich.location import location_to_country
from jobcopilot.enrich.reposts import repost_counts
from jobcopilot.enrich.requirements import required_languages, years_asked
from jobcopilot.enrich.salary import parse_salary, parse_variable_salary
from jobcopilot.enrich.seniority import seniority_from_title
from jobcopilot.models import Job, job_id

FIX = Path(__file__).parent / "fixtures" / "enrich"
RATES = {"EUR": 1.0, "USD": 1.25, "GBP": 0.8, "CHF": 1.0, "SEK": 10.0}


# ---- language -------------------------------------------------------------------------------
@pytest.mark.parametrize("text,expected", [
    ("We are looking for an experienced engineer to join our growing team in Amsterdam.", "en"),
    ("Nous recherchons un ingénieur expérimenté pour rejoindre notre équipe à Paris dès que possible.", "fr"),
    ("Wir suchen eine erfahrene Entwicklerin für unser wachsendes Team in München, ab sofort.", "de"),
    ("Buscamos un ingeniero con experiencia para unirse a nuestro equipo en Madrid lo antes posible.", "es"),
    ("short", ""),
    ("", ""),
])
def test_detect_language(text, expected):
    assert detect_language(text) == expected


# ---- seniority ------------------------------------------------------------------------------
@pytest.mark.parametrize("title,expected", [
    ("Senior Product Manager", "senior"),
    ("Sr. Data Analyst", "senior"),
    ("Staff Engineer", "senior"),
    ("Junior Designer", "junior"),
    ("Graduate Software Engineer", "junior"),
    ("Marketing Intern", "intern"),
    ("Praktikum Marketing (m/w/d)", "intern"),
    ("Stagiaire Communication", "intern"),
    ("Werkstudent Vertrieb", "intern"),
    ("Working Student - AI Enablement", "intern"),
    ("Apprenticeship Program Operations Manager", ""),
    ("Directeur Commercial", "executive"),
    ("Head of Growth", "executive"),
    ("VP Engineering", "executive"),
    ("Software Engineer II", "mid"),
    ("Account Executive", ""),
    ("", ""),
])
def test_seniority(title, expected):
    assert seniority_from_title(title) == expected


# ---- location -------------------------------------------------------------------------------
@pytest.mark.parametrize("loc,expected", [
    ("Paris", "FR"), ("Dublin", "IE"), ("Dublin, Ireland", "IE"), ("Berlin", "DE"),
    ("Deutschland", "DE"), ("München, Deutschland", "DE"), ("Wien", "AT"), ("Zürich", "CH"),
    ("España", "ES"), ("Sverige", "SE"), ("Nederland", "NL"), ("Polska", "PL"),
    ("Tirana, Albania", "AL"), ("Andorra la Vella, Andorra", "AD"),
    ("Sarajevo, Bosnia and Herzegovina", "BA"), ("Vaduz, Liechtenstein", "LI"),
    ("Monaco", "MC"), ("Chisinau, Moldova", "MD"), ("Podgorica, Montenegro", "ME"),
    ("Skopje, North Macedonia", "MK"), ("Belgrade, Serbia", "RS"), ("San Marino", "SM"),
    ("Kyiv, Ukraine", "UA"), ("Pristina, Kosovo", "XK"), ("Remote - Serbia", "RS"),
    ("Springfield", ""), ("Remote", ""), ("", ""),
])
def test_location_to_country(loc, expected):
    assert location_to_country(loc) == expected


# ---- salary ---------------------------------------------------------------------------------
@pytest.mark.parametrize("text,lo,hi,cur,period,eur", [
    ("Salary: €50,000 - €70,000 per year", 50000, 70000, "EUR", "year", 60000.0),
    ("Gehalt: 3.500 € brutto pro Monat", 3500, 3500, "EUR", "month", 42000.0),
    ("Rémunération : 3 500 € brut par mois", 3500, 3500, "EUR", "month", 42000.0),
    ("Salario: 30.000 - 36.000 EUR anuales", 30000, 36000, "EUR", "year", 33000.0),
    ("Salary £45k-£55k", 45000, 55000, "GBP", "year", 62500.0),
    ("$120k base", 120000, 120000, "USD", "year", 96000.0),
    ("CHF 90'000 pro Jahr", 90000, 90000, "CHF", "year", 90000.0),
    ("€4.200,50 pro Monat", 4200.5, 4200.5, "EUR", "month", 50406.0),
    ("Compensation: 60,000 EUR", 60000, 60000, "EUR", "year", 60000.0),
    ("€45 per hour", 45, 45, "EUR", "hour", None),
    ("500 SEK per day", 500, 500, "SEK", "day", None),
])
def test_parse_salary(text, lo, hi, cur, period, eur):
    s = parse_salary(text, RATES)
    assert s is not None
    assert (s.min, s.max, s.currency, s.period, s.eur_year) == (lo, hi, cur, period, eur)


@pytest.mark.parametrize("text", ["", "Our 2024 plan", "Team of 50 people", "10 years of experience", "Competitive salary"])
def test_no_salary(text):
    assert parse_salary(text, RATES) is None


# Misparsed real phrases (slice 1.8 run) and their neighbours: none of these is pay.
@pytest.mark.parametrize("text", [
    "15 000 EUR de volume de paiement mensuel",
    "Nos clients traitent 15 000 EUR de volume de paiement mensuel en moyenne",
    "We process EUR 3.5B GMV annually",
    "Company raised EUR 40M in funding, annual revenue EUR 12,000,000",
    "Annual budget of EUR 250,000 for tooling",
    "Work with iron 50k tonnes per year of steel",     # "iron" must not read as RON
    "Patron 25,000 members",
    "Team budget 120,000 EUR",
])
def test_not_pay(text):
    assert parse_salary(text, RATES) is None


@pytest.mark.parametrize("text,cur", [
    ("Salary 50,000 RON per year", "RON"),
    ("Salary: 50 000 lei... 12,000 RON gross per month", "RON"),
    ("Gross pay €50,000", "EUR"),
])
def test_currency_comes_from_adjacent_text(text, cur):
    s = parse_salary(text, RATES)
    assert s is not None and s.currency == cur


def test_pay_context_needed_without_period():
    assert parse_salary("60,000 EUR", RATES) is None
    assert parse_salary("Base salary 60,000 EUR", RATES).period == "year"


def test_unknown_currency_rate_gives_no_eur():
    s = parse_salary("£50,000 per year", {"EUR": 1.0})
    assert s and s.currency == "GBP" and s.eur_year is None


def test_fx_file_is_real_and_dated():
    rates = load_rates()
    assert rates["EUR"] == 1.0 and rates["USD"] > 0 and rates["GBP"] > 0


# ---- requirements ---------------------------------------------------------------------------
@pytest.mark.parametrize("text,expected", [
    ("5+ years of experience in B2B sales", 5),
    ("At least 3 years' experience with SQL", 3),
    ("3-5 years of relevant experience", 3),
    ("Minimum of 2 years professional experience", 2),
    ("5 ans d'expérience minimum dans la vente", 5),
    ("Vous justifiez de 3 à 5 ans d'expérience", 3),
    ("Mindestens 3 Jahre Berufserfahrung im Vertrieb", 3),
    ("Más de 5 años de experiencia en marketing", 5),
    ("3 years experience in Python and 7+ years of experience leading teams", 7),
    ("We were founded 10 years ago and have grown fast", None),
    ("- 5+ years in solutions engineering or sales engineering", 5),
    ("Requirements\n\u2022 3 to 5 years as a consultant", 3),
    ("A senior role. Typically 5+ years in value engineering or consulting.", 5),
    ("10 years in business and still growing", None),
    ("- 2+ years as a Deployment Strategist OR 2+ years at a startup. (Alternatively: 5+ years in a client-facing role)", 2),
    ("- 5+ years of experience in sales or 3+ years of experience in consulting", 3),
    ("- 3+ years of experience with SQL or Python\n- 6+ years of experience in data", 6),
    ("Madrid for an onboarding period of 2 years and then Stockholm", None),
    ("No experience needed", None),
    ("", None),
])
def test_years_asked(text, expected):
    assert years_asked(text) == expected


@pytest.mark.parametrize("text,expected", [
    ("Fluent French required.", ["fr:fluent"]),
    ("Fluent in English and German.", ["de:fluent", "en:fluent"]),
    ("Courant en allemand exigé.", ["de:fluent"]),
    ("Vous maîtrisez l'anglais et le français (langue maternelle).", ["en:native", "fr:native"]),
    ("Verhandlungssicheres Deutsch und fließend Englisch", ["de:fluent", "en:fluent"]),
    ("Se requiere español nativo.", ["es:native"]),
    ("Spanish at B2 level", ["es:professional"]),
    ("French is a plus.", []),
    ("An excellent communicator in both English and German (non-negotiable) - additional languages are a big plus",
     ["de:fluent", "en:fluent"]),   # a real posting, 21 Dec 2026: the plus is about other languages
    ("Fluent English; other languages, such as German, are a plus.", ["en:fluent"]),
    ("Allemand souhaité, un atout.", []),
    ("Englisch von Vorteil, fließend.", []),
    ("English-speaking international team", []),
    ("Great benefits", []),
])
def test_required_languages(text, expected):
    assert required_languages(text) == expected


# ---- reposts --------------------------------------------------------------------------------
def _job(ext, title="Product Manager", company="Acme", loc="Paris, France"):
    return Job(id=job_id("greenhouse", "acme", ext), ats="greenhouse", board="acme", external_id=ext,
               company=company, title=title, url="https://example.test/" + ext, location_raw=loc)


def test_repost_counts_live_and_history():
    a, b, c = _job("1"), _job("2", title="Product  manager"), _job("3", title="Designer")
    old = _job("0", company="ACME")
    counts = repost_counts([a, b, c], history=[old])
    assert counts[a.id] == 2 and counts[b.id] == 2   # each sees the other plus the closed one
    assert c.id not in counts


def test_repost_differs_by_location_and_ignores_self():
    a, b = _job("1", loc="Paris"), _job("2", loc="Lyon")
    assert repost_counts([a, b]) == {}
    assert repost_counts([a], history=[a]) == {}


# ---- SmartRecruiters description refetch ----------------------------------------------------
def test_smartrecruiters_description_from_fixture():
    payload = json.loads((FIX / "smartrecruiters_posting_ubisoft2.json").read_text(encoding="utf-8"))
    text = description_from_smartrecruiters(payload)
    assert len(text) > 500 and "<" not in text
    assert len(text) <= 6000


def test_smartrecruiters_description_bad_payload():
    from jobcopilot.collect.common import BoardError
    with pytest.raises(BoardError):
        description_from_smartrecruiters({"nope": 1})


@respx.mock
def test_refetch_description_calls_posting_endpoint():
    payload = json.loads((FIX / "smartrecruiters_posting_ubisoft2.json").read_text(encoding="utf-8"))
    job = Job(id="x", ats="smartrecruiters", board="ubisoft2", external_id="744000155022229",
              company="Ubisoft", title="Rigger", url="u")
    route = respx.get("https://api.smartrecruiters.com/v1/companies/ubisoft2/postings/744000155022229").mock(
        return_value=httpx.Response(200, json=payload))
    assert len(refetch_description(job)) > 500
    assert route.called


def test_refetch_leaves_other_ats_alone():
    job = Job(id="x", ats="lever", board="b", external_id="1", company="c", title="t", url="u", description="kept")
    assert refetch_description(job) == "kept"


# ---- ESCO -----------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def matcher():
    with (FIX / "esco_skills_sample.csv").open(newline="", encoding="utf-8") as fh:
        return SkillMatcher(list(csv.DictReader(fh)))


def test_esco_version_is_pinned():
    assert ESCO_VERSION == "v1.2.0"


def test_esco_matches_labels_and_bare_names(matcher):
    labels = {s.label for s in matcher.match("You will manage budgets, write SQL and some Python every day.")}
    assert {"manage budgets", "SQL", "Python (computer programming)"} <= labels
    assert matcher.match("") == []


def test_esco_no_partial_word_matches(matcher):
    assert matcher.match("rebudgeting exercises") == []


# ---- whole pipeline -------------------------------------------------------------------------
def test_enrich_job_fills_fields_and_never_blocks():
    job = _job("9", title="Senior Product Manager", loc="Dublin")
    job.description = ("We are looking for a Senior Product Manager to lead our roadmap at our Dublin office. "
                       "You bring 8+ years of experience and a STEM degree. Fluent French is required. "
                       "Salary: €90,000 - €110,000 per year.")
    enrich_job(job, rates=RATES)
    assert (job.language, job.seniority, job.country) == ("en", "senior", "IE")
    assert job.years_asked == 8 and job.languages_required == ["fr:fluent"]
    assert job.salary_eur_year == 100000.0 and job.salary_period == "year"
    # enrichment only annotates: it never touches the S0 fields
    assert job.s0_pass is False and job.s0_reason == ""


def test_enrich_job_keeps_adapter_country():
    job = _job("9", loc="Paris")
    job.country = "DE"
    enrich_job(job, rates=RATES)
    assert job.country == "DE"


# ---- not-guaranteed salary wording (slice 1.14) ---------------------------------------------
@pytest.mark.parametrize("text", [
    "Verdienst über Provision: bis zu 100.000 EUR pro Jahr realistisch",       # real case: Cyrus Digital
    "Earn up to $120,000 per year",
    "Gehalt bis zu 80.000 EUR pro Jahr",
    "Salaire : jusqu'à 70 000 € par an",
    "Salario hasta 60.000 EUR anuales",
    "OTE €90,000 per year",
    "Commission: €100,000 per year uncapped",
    "Provision bis 5.000 EUR pro Monat",
    "Variable compensation of €40,000 per year",
    "Annual bonus of €20,000 per year",
])
def test_not_guaranteed_figure_is_kept_apart(text):
    assert parse_salary(text, RATES) is None, text
    var = parse_variable_salary(text, RATES)
    assert var is not None and not var.guaranteed, text


def test_base_and_variable_are_split():
    text = "Salary: 60,000 EUR per year. On top, commission up to 40,000 EUR per year."
    base, var = parse_salary(text, RATES), parse_variable_salary(text, RATES)
    assert base.max == 60000 and base.guaranteed
    assert var.max == 40000 and not var.guaranteed


def test_plain_base_figure_has_no_variable_part():
    assert parse_variable_salary("Salary: 60,000 EUR per year", RATES) is None


def test_enrich_job_never_puts_a_variable_figure_in_the_base_salary():
    j = Job(id="x", ats="a", board="b", external_id="1", company="C", title="Sales",
            url="https://example.test", description="Verdienst über Provision: bis zu 100.000 EUR pro Jahr realistisch")
    enrich_job(j, rates=RATES)
    assert j.salary_eur_year is None and j.salary_variable_eur_year == 100000.0
    assert "100000" in j.salary_variable_raw


# ---- salary faults found on the live list, 30 Dec 2026 ---------------------------------------

@pytest.mark.parametrize("text", [
    "We automate how over $275B in annualized spend flows in and out",       # was $27
    "the future of a $10T industry, 1.6 million paid decisions a year",      # was $1
    "managing more than \u00a3500K of paid media a year",                     # was a salary of 500,000
    "Salary: \u00a334,700 GBP Gross per month",                               # a slip: nobody is paid that monthly
    "Erholungsbeihilfe in H\u00f6he von 156 \u20ac netto j\u00e4hrlich",           # a yearly holiday benefit
    "~$1,800 in annual savings per member", "turnover of around Rs. 13,200 crores per year"])
def test_figures_that_are_not_a_salary(text):
    assert parse_salary(text, {**RATES, "INR": 100.0}) is None


@pytest.mark.parametrize("text, country, currency", [
    ("Base salary $90,000 - $110,000 per year", "CA", "CAD"), ("Base salary $90,000 - $110,000 per year", "AU", "AUD"),
    ("Base salary $90,000 - $110,000 per year", "US", "USD"), ("Base salary $90,000 - $110,000 per year", "", "USD"),
    ("Base salary $90,000 USD per year", "CA", "USD"), ("Base salary $90,000 CAD per year", "US", "CAD"),
    ("US base salary $100,000-$143,000. UK base salary \u00a360,000-\u00a380,000", "GB", "GBP")])
def test_the_dollar_sign_is_the_dollar_of_the_country(text, country, currency):
    assert parse_salary(text, None, country).currency == currency


@pytest.mark.parametrize("text, lo, hi", [
    ("CTC: \u20b930\u201348 lakh per annum (LPA)", 3_000_000, 4_800_000), ("CTC 15 LPA", 1_500_000, 1_500_000),
    ("CTC \u20b912,00,000 per annum", 1_200_000, 1_200_000), ("Salary Range: 3,700,000 - 5,500,000 INR", 3_700_000, 5_500_000)])
def test_rupee_salaries(text, lo, hi):
    s = parse_salary(text, {"INR": 100.0}, "IN")
    assert (s.min, s.max, s.currency, s.period, s.eur_year) == (lo, hi, "INR", "year", (lo + hi) / 200)


def test_a_k_after_a_full_figure_does_not_make_millions():
    s = parse_salary("Salary: $150,000-$170,000k annually", RATES, "US")
    assert (s.min, s.max) == (150000, 170000)


@pytest.mark.parametrize("title,expected", [
    ("Solutions Consultant (French-speaking)", ["fr:fluent"]),
    ("Integration Engineer (French Speaker)", ["fr:fluent"]),
    ("SAP SD Consultant with German", ["de:fluent"]),
    ("Customer Service Representative with German and English", ["de:fluent", "en:fluent"]),
    ("Customer Education Specialist (German/English)", ["de:fluent", "en:fluent"]),
    ("Customer Support Agent - Turkish speaker", ["tr:fluent"]),
    ("Mid Market Account Executive - English Speaking", ["en:fluent"]),
    ("Business Analyst, Dutch Market", []),
    ("Partner Manager with French clients", []),
    ("Implementation Consultant", []),
])
def test_a_title_that_names_the_working_language(title, expected):
    from jobcopilot.enrich.requirements import title_languages
    assert title_languages(title) == expected


def test_coding_demand_is_counted_by_kind():
    from jobcopilot.enrich.requirements import coding_asked
    assert coding_asked("Run discovery, configure the product and train users. Basic Python is a plus.") == 0
    assert coding_asked("5 years of software engineering experience, a degree in Computer Science, strong Python, and you "
                        "ship code to production codebases in TypeScript.") == 5
