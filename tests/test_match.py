"""S0 rules and S1 scoring (slice 1.9). No network: S1 runs on a stub embedder."""

from __future__ import annotations

from datetime import date

import pytest

from jobcopilot import config
from jobcopilot.enrich import enrich_job
from jobcopilot.match import S0Rules, S1Scorer
from jobcopilot.match.s1 import EmbeddingCache
from jobcopilot.match.roles import engineering_build_role, regulated_profession
from jobcopilot.match.s1 import duties_text, freshness, profile_lines
from jobcopilot.models import Job, job_id

PREFS = {
    "markets": {"europe": ["DE", "FR", "NL", "NO"], "english_speaking": ["US"], "switched_off": ["IN"]},
    "remote": {"accept_worldwide": True, "accept_region_terms": ["europe", "emea", "eu", "worldwide", "anywhere"]},
    "hard_exclusions": {"internships": True, "executive_titles": False, "required_languages_except": ["en"],
                        "engineering_build_roles": True, "regulated_professions": True},
    "languages": {"en": "C2", "es": "B1", "de": "A2", "hi": "native"},
}


def _job(title="Partner Success Manager", ext="1", **kw):
    return Job(id=job_id("greenhouse", "acme", ext), ats="greenhouse", board="acme", external_id=ext,
               company="Acme", title=title, url="https://example.test/1", **kw)


def _s0(job, prefs=PREFS):
    return S0Rules(prefs).apply(enrich_job(job))


# ---------------------------------------------------------------- S0

SOFT = [
    "5+ years of experience in partner management required.",
    "You need at least 7 years of relevant experience.",
    "STEM degree required (Computer Science, Engineering or Mathematics).",
    "A Master's degree in a STEM field is mandatory. 10+ years experience. PhD preferred.",
    "Must have 5+ years with Salesforce, Tableau and SQL. MBA required. Certified PMP.",
    "Mindestens 5 Jahre Berufserfahrung und ein abgeschlossenes MINT-Studium.",
]


@pytest.mark.parametrize("text", SOFT)
def test_soft_requirements_never_drop_a_job(text):
    job = _s0(_job(location_raw="Berlin, Germany", description=f"Great partner role in Berlin. {text}"))
    assert job.s0_pass and job.s0_reason == ""


def test_soft_requirements_never_drop_a_job_with_the_real_preferences():
    rules = S0Rules(config.preferences())
    for text in SOFT:
        job = rules.apply(enrich_job(_job(location_raw="Amsterdam, Netherlands", description=text)))
        assert job.s0_pass, (text, job.s0_reason)


def test_market_rule_drops_switched_off_and_unlisted_countries_only():
    assert _s0(_job(location_raw="Paris, France")).s0_pass
    assert _s0(_job(location_raw="New York, NY", country="US")).s0_pass
    off = _s0(_job(location_raw="Bangalore, India", country="IN"))
    assert not off.s0_pass and off.s0_reason == "market: IN is not in preferences markets"
    assert not _s0(_job(country="BR", location_raw="Sao Paulo")).s0_pass


def test_a_two_letter_location_suffix_never_drops_a_job():
    # enrichment reads "NY" or "UK" as a country code; a state or province code is not a clear country
    for loc, code in (("New York, NY", "NY"), ("Atlanta, GA", "GA"), ("London, UK", "UK"), ("Toronto, ON", "ON")):
        assert _s0(_job(location_raw=loc, country=code)).s0_pass, loc
    assert not _s0(_job(location_raw="Lagos, LA, Nigeria", country="NG")).s0_pass


def test_unknown_country_is_never_a_reason_to_drop():
    assert _s0(_job(location_raw="")).s0_pass
    assert _s0(_job(location_raw="Somewhere nice")).s0_pass


def test_remote_job_outside_markets_is_kept_when_region_is_accepted():
    kept = _s0(_job(country="BR", remote="remote", location_raw="Remote - EMEA or Brazil"))
    assert kept.s0_pass
    dropped = _s0(_job(country="BR", remote="remote", location_raw="Remote - Brazil"))
    assert not dropped.s0_pass and dropped.s0_reason.startswith("market:")


def test_internships_are_dropped_executives_only_when_switched_on():
    intern = _s0(_job(title="Marketing Intern (6 months)"))
    assert not intern.s0_pass and intern.s0_reason.startswith("internship:")
    assert _s0(_job(title="Head of Partnerships")).s0_pass  # executive_titles: false -> ranked, not dropped
    on = {**PREFS, "hard_exclusions": {**PREFS["hard_exclusions"], "executive_titles": True}}
    assert _s0(_job(title="Head of Partnerships"), on).s0_reason.startswith("executive:")


def test_language_rule_drops_only_fluent_requirements_above_own_level():
    de = _s0(_job(description="Fluent German (C1) is required for this client-facing role."))
    assert not de.s0_pass and de.s0_reason == "language: de required at fluent level"
    assert _s0(_job(description="Fluent English is required.")).s0_pass                 # except list
    assert _s0(_job(description="German is a plus.")).s0_pass                           # a plus is not required
    assert _s0(_job(description="Good command of Spanish (B2) is required.")).s0_pass    # below fluent never drops
    assert _s0(_job(description="Fluent Hindi is required.")).s0_pass                   # own level is native
    assert _s0(_job(description="Mentioning German without a level.")).s0_pass


@pytest.mark.parametrize("title", [
    "Senior Software Engineer", "Backend Engineer (Go)", "Machine Learning Engineer", "Software Engineer, Backend",
    "Full-Stack Developer", "Data Engineer", "iOS Developer", "Softwareentwickler (m/w/d)", "Développeur Python",
    "Site Reliability Engineer", "DevOps Engineer", "AI Engineer", "Banking Sector | Senior .NET Developer",
    "Senior Salesforce Developer - Paris", "Software Engineer, Model Deployment- ChatGPT Engineering",
    # a consulting company or a client platform in the title is still a build role (live titles, 18 Nov 2026)
    "Senior Java Backend Developer - Tieto Tech Consulting (m/f/d)", "Senior Client Platform Engineer",
    "Software Engineer, Backend (Continuous Delivery)", "Field Service Engineer - Software",
])
def test_engineering_build_roles_are_dropped(title):
    job = _s0(_job(title=title))
    assert not job.s0_pass and job.s0_reason.startswith("engineering:"), title


@pytest.mark.parametrize("title", [
    "Solutions Engineer", "Sales Engineer", "Forward Deployed Engineer", "Engineering Manager", "Business Developer",
    "Developer Relations Lead", "Data Analyst", "Product Manager, Machine Learning", "Implementation Consultant",
    "Customer Success Engineer", "Product Developer (Footwear)", "Sales Developer", "Developer Engagement Lead",
    "Curriculum Developer - Healthcare Generalist",
    # customer-facing engineering titles seen on live boards (18 Nov 2026)
    "Applied AI Engineer - Startups", "Forward Deployed Engineer - Software Engineer - United Kingdom",
    "Applied AI, Forward Deployed Machine Learning Engineer - London", "Implementation Engineer, AI",
    "Forward Deployed AI Engineer", "Deployment Engineer - London",
    # consultant, presales, field-application and AI-consulting titles (live boards, 18 Nov 2026)
    "AI Engineer / Consultant", "Senior Data Engineer Consultant", "Pre Sales Engineer - Data",
    "Senior Principal Presales Systems Engineer, Cloud and AI Networking", "Field Application Engineer - AI Software & Hardware",
    "Lead AI Engineer (w/m/d) IT-Consulting", "Early Career Consult Program - Associate AI Engineer",
    "Deals Advisory - AI Engineer - Senior Associate",
])
def test_unclear_or_non_coding_titles_are_kept(title):
    assert engineering_build_role(title) == "", title


def test_s0_counts_drops_by_rule():
    jobs = [_job(title="Intern", ext="1"), _job(title="Data Engineer", ext="2"), _job(ext="3")]
    drops = S0Rules(PREFS).apply_all([enrich_job(j) for j in jobs])
    assert drops == {"internship": 1, "engineering": 1}
    assert [j.s0_pass for j in jobs] == [False, False, True]


def test_real_preferences_load():
    rules = S0Rules(config.preferences())
    assert "NO" in rules.markets and "IN" in rules.markets and rules.internships


# ---------------------------------------------------------------- S1

PROFILE = """# Capability profile

Preamble that is not a capability.

## Proven

- Partner consulting: diagnosed and resolved partner cases
  across catalogue and billing.
- Company research for **investors**.

## Direction ideas (open hypotheses, never used as a filter)

Customer onboarding; presales.
"""


def test_profile_lines_skip_preamble_and_split_ideas():
    assert profile_lines(PROFILE) == [
        "Partner consulting: diagnosed and resolved partner cases across catalogue and billing",
        "Company research for investors", "Customer onboarding", "presales"]
    assert len(profile_lines((config.CONFIG_DIR / "capability_profile.md").read_text(encoding="utf-8"))) >= 10


def test_duties_text_starts_at_the_duties_heading():
    job = _job(title="Partner Manager", description="About us: we sell shoes. " * 40 + "Responsibilities: onboard partners.")
    assert duties_text(job).startswith("Partner Manager\nResponsibilities: onboard partners")
    assert duties_text(_job(title="X", description="Plain text")) == "X\nPlain text"


def test_freshness_falls_to_zero_over_thirty_days():
    today = date(2026, 10, 13)
    assert freshness(_job(posted_at="2026-10-13"), today) == 1.0
    assert freshness(_job(first_seen="2026-09-28T06:00:00+00:00"), today) == pytest.approx(0.5)
    assert freshness(_job(posted_at="2026-01-01"), today) == 0.0
    assert freshness(_job(), today) == 0.0


def _stub_embed(texts):
    """Bag of three topics, enough to rank: partner, research, engineering."""
    topics = (("partner", "onboard", "customer"), ("research", "investor"), ("kubernetes", "backend", "code"))
    return [[1.0 + sum(t.lower().count(w) for w in words) * 5 for words in topics] for t in texts]


def test_s1_ranks_by_profile_similarity_then_freshness_and_never_drops():
    today = date(2026, 10, 13)
    fit = _job(title="Partner Onboarding Manager", ext="1", description="Onboard customer partners.", posted_at="2026-10-01")
    far = _job(title="Platform Lead", ext="2", description="Kubernetes backend code.", posted_at="2026-10-13")
    dropped = _job(title="Intern", ext="3", s1_score=9.0)
    for j in (fit, far):
        j.s0_pass = True
    scorer = S1Scorer(PROFILE, _stub_embed, today)
    assert scorer.score_all([fit, far, dropped]) == 2
    assert fit.s1_score > far.s1_score > 0
    assert dropped.s1_score == 0.0
    assert all(j.s0_pass for j in (fit, far))  # S1 never changes S0


def test_s1_needs_a_profile():
    with pytest.raises(ValueError):
        S1Scorer("# empty\n", _stub_embed, date(2026, 10, 13))


def _counting_embed():
    seen: list[str] = []

    def embed(texts):
        seen.extend(texts)
        return _stub_embed(texts)

    return embed, seen


def test_embedding_cache_skips_unchanged_jobs_and_survives_a_reload(tmp_path):
    today = date(2026, 10, 13)
    path = tmp_path / "emb.json"
    fit = _job(title="Partner Onboarding Manager", ext="1", description="Onboard customer partners.")
    far = _job(title="Platform Lead", ext="2", description="Kubernetes backend code.")
    for j in (fit, far):
        j.s0_pass = True
    embed, seen = _counting_embed()
    S1Scorer(PROFILE, embed, today, EmbeddingCache(path)).score_all([fit, far])
    first = (fit.s1_score, far.s1_score)
    seen.clear()
    S1Scorer(PROFILE, embed, today, EmbeddingCache(path)).score_all([fit, far])  # new object reads the file
    assert [t for t in seen if "Partner Onboarding" in t or "Platform Lead" in t] == []
    assert (fit.s1_score, far.s1_score) == first

    fit.description = "Onboard customer partners and investors."  # changed text is embedded again
    seen.clear()
    S1Scorer(PROFILE, embed, today, EmbeddingCache(path)).score_all([fit, far])
    assert len([t for t in seen if t.startswith("Partner Onboarding")]) == 1
    assert not any(t.startswith("Platform Lead") for t in seen)


def test_embedding_cache_prunes_gone_jobs_and_ignores_other_models(tmp_path):
    path = tmp_path / "emb.json"
    cache = EmbeddingCache(path)
    cache.embed(["a", "b"], _stub_embed)
    cache.prune(["a"])
    cache.save()
    assert list(EmbeddingCache(path).vectors) == [EmbeddingCache.key("a")]
    assert EmbeddingCache(path, model="other").vectors == {}
    path.write_text("not json", encoding="utf-8")
    assert EmbeddingCache(path).vectors == {}


@pytest.mark.parametrize("title", [
    "Médecin Généraliste", "Doctor (m/w/d)", "Arzt für Innere Medizin", "Ärztin", "Facharzt Radiologie",
    "Registered Nurse", "Infirmier diplômé d'État", "Pflegefachkraft (m/w/d)", "Pharmacist", "Pharmacien adjoint",
    "Apotheker/in", "Corporate Lawyer", "Avocat collaborateur", "Rechtsanwalt (m/w/d)", "Solicitor, Employment",
    "Licensed Teacher, Grade 5",
])
def test_regulated_professions_are_dropped(title):
    job = _s0(_job(title=title))
    assert not job.s0_pass and job.s0_reason.startswith("regulated:"), title


@pytest.mark.parametrize("title", [
    "Legal Counsel", "Doctor of Philosophy Researcher", "Teacher Trainer", "Customer Success Manager, Healthcare",
    "Pharmacy Partnerships Manager", "Arzthelferin Recruiter", "Nursery Partnerships Lead", "Head of Legal Operations",
])
def test_unclear_titles_are_not_regulated(title):
    assert regulated_profession(title) == "", title


def test_regulated_rule_follows_the_preference():
    prefs = {**PREFS, "hard_exclusions": {**PREFS["hard_exclusions"], "regulated_professions": False}}
    assert _s0(_job(title="Médecin Généraliste"), prefs).s0_pass


def test_vectorised_similarity_matches_the_per_job_formula():
    import math
    import random

    rng = random.Random(1)
    profile = [[rng.gauss(0, 1) for _ in range(8)] for _ in range(5)]
    jobs = [[rng.gauss(0, 1) for _ in range(8)] for _ in range(20)]
    scorer = S1Scorer(PROFILE, lambda texts: [profile[i % 5] for i in range(len(texts))], date(2026, 10, 14))
    scorer.profile = s1_unit_rows(profile)

    def by_hand(v):
        n = math.sqrt(sum(x * x for x in v))
        u = [x / n for x in v]
        sims = sorted((sum(a * b for a, b in zip(u, [x / math.sqrt(sum(y * y for y in p)) for x in p]))
                       for p in profile), reverse=True)[:3]
        return max(0.0, sum(sims) / 3)

    got = scorer.similarities(jobs)
    for v, g in zip(jobs, got):
        assert abs(by_hand(v) - float(g)) < 1e-5


def s1_unit_rows(rows):
    import numpy as np

    from jobcopilot.match.s1 import _unit_rows
    return _unit_rows(np.asarray(rows, dtype=np.float32))


def test_embedding_time_budget_scores_cached_jobs_and_leaves_new_ones_waiting(tmp_path):
    today = date(2026, 10, 14)
    path = tmp_path / "vectors.npz"
    old = _job(title="Partner Onboarding Manager", ext="1", description="Onboard customer partners.")
    old.s0_pass, old.first_seen = True, "2026-10-01T00:00:00Z"
    S1Scorer(PROFILE, _stub_embed, today, EmbeddingCache(path)).score_all([old])   # cached now
    new = _job(title="Customer Implementation Lead", ext="2", description="Implement for customers.")
    new.s0_pass, new.first_seen = True, "2026-10-14T00:00:00Z"
    embed, seen = _counting_embed()
    scorer = S1Scorer(PROFILE, embed, today, EmbeddingCache(path), embed_seconds=0)
    seen.clear()                               # the profile lines are embedded at construction
    assert scorer.score_all([old, new]) == 1   # only the cached job is scored
    assert old.s1_score > 0 and new.s1_score == 0.0 and scorer.waiting == 1
    assert not any(t.startswith("Customer Implementation") for t in seen)


def test_embedding_cache_file_is_compact_numpy_not_json(tmp_path):
    path = tmp_path / "vectors.npz"
    cache = EmbeddingCache(path)
    cache.embed(["a", "b"], _stub_embed)
    cache.save()
    assert path.read_bytes()[:2] == b"PK"      # a NumPy .npz (zip) archive
    assert len(EmbeddingCache(path).vectors) == 2
