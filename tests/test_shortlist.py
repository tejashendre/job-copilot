"""Shortlist rules and the Europe view. Uses the real config files, so a config edit that breaks a rule fails here."""

import json

import pytest

from jobcopilot import config
from jobcopilot.shortlist import build as sb
from jobcopilot.shortlist.rules import APPLY_NOW, REVIEW, SKIP, STRETCH, Rules, assess, eligibility_state


@pytest.fixture(scope="module")
def rules():
    return Rules(config.target_profile(), config.portfolio())


CUSTOMER = ("You will run customer discovery with business stakeholders, map their processes, scope AI "
            "prototypes and demos, integrate them with APIs, drive adoption and measure the business value (ROI).")
TECH = ("You will design and build backend services on Kubernetes, write unit tests and code reviews, "
        "run model training on GPU clusters and own infrastructure as code with Terraform.")


def job(**kw):
    base = {"id": "j1", "title": "Solutions Engineer", "company": "Acme", "country": "DE", "visa": "CHECK",
            "description": CUSTOMER, "knockout_question": "", "years_asked": None, "languages_required": [],
            "location_raw": "Berlin", "url": "https://example.com/j1", "first_seen": "2026-11-10T00:00:00+00:00"}
    base.update(kw)
    return base


# Difficult pairs from the brief: customer-facing AI roles must survive, backend AI roles must not be APPLY NOW.

@pytest.mark.parametrize("title", ["AI Solutions Engineer", "Customer Engineer", "Forward Deployed Engineer, AI",
                                   "Implementation Consultant", "AI Transformation Analyst"])
def test_customer_facing_roles_are_not_dropped_by_title(rules, title):
    a = assess(job(title=title), rules, "confirmed_right_to_work")
    assert a.klass != SKIP
    assert a.klass == APPLY_NOW


def test_backend_ai_engineer_is_technical_stretch_not_apply(rules):
    # Customer words plus heavy technical core: worth a look, never APPLY NOW.
    a = assess(job(title="AI Engineer", description=CUSTOMER + " " + TECH), rules, "confirmed_right_to_work")
    assert a.klass == STRETCH
    assert a.tech_hits >= 3


def test_pure_backend_role_with_no_customer_work_is_skipped(rules):
    a = assess(job(title="AI Engineer", description=TECH), rules, "confirmed_right_to_work")
    assert a.klass == SKIP


def test_cold_sales_title_is_skipped(rules):
    a = assess(job(title="Business Development Representative", description=CUSTOMER), rules, "confirmed_right_to_work")
    assert a.klass == SKIP
    assert "cold-sales role in the title" in a.reasons[-1]


def test_cold_sales_word_only_in_description_asks_a_question_instead_of_skipping(rules):
    text = CUSTOMER + " We do not do cold calling; you consult with existing clients."
    a = assess(job(title="Solutions Consultant", description=text), rules, "confirmed_right_to_work")
    assert a.klass != SKIP
    assert any("outbound or consultative" in q for q in a.questions)


def test_soft_requirements_never_block(rules):
    a = assess(job(years_asked=5, languages_required=["fr"], knockout_question=""), rules, "confirmed_right_to_work")
    assert a.klass != SKIP
    assert any("never blocks" in g for g in a.gaps)


def test_implausible_years_are_a_question_not_a_fact(rules):
    a = assess(job(years_asked=25), rules, "confirmed_right_to_work")
    assert any("parsing error" in q for q in a.questions)
    assert not any("asks 25 years" in g for g in a.gaps)


# Eligibility is the owner's fact, never inferred.

def test_unknown_eligibility_is_never_apply_now(rules):
    a = assess(job(), rules, "unknown")
    assert a.eligibility == "unconfirmed"
    assert a.klass == REVIEW
    assert any("right to work" in q for q in a.questions)


def test_confirmed_right_to_work_allows_apply_now(rules):
    assert assess(job(), rules, "confirmed_right_to_work").klass == APPLY_NOW


def test_sponsorship_needed_needs_an_open_route_when_silent_postings_are_off(rules, monkeypatch):
    monkeypatch.setattr(rules, "apply_silent", False)
    assert assess(job(visa="OPEN"), rules, "needs_sponsorship").klass == APPLY_NOW
    assert assess(job(visa="CHECK"), rules, "needs_sponsorship").klass == REVIEW


def test_silent_posting_is_apply_now_with_the_sponsorship_question_when_the_owner_chose_it(rules, monkeypatch):
    monkeypatch.setattr(rules, "apply_silent", True)
    a = assess(job(visa="CHECK", country="DE"), rules, "needs_sponsorship")
    assert a.klass == APPLY_NOW and a.eligibility == "sponsor_ask"
    assert any("ask the employer about sponsorship" in q for q in a.questions)
    assert a.work_answer == "I will need visa sponsorship to work in Germany."
    refused = job(visa="CHECK", visa_reason='DE: x; posting says "we do not sponsor visas"')
    r = assess(refused, rules, "needs_sponsorship")
    assert r.klass == REVIEW and r.posting_refuses             # a posting that rules sponsorship out stays REVIEW
    assert assess(job(visa="CHECK"), rules, "needs_sponsorship", assumed=True).klass == REVIEW   # never on an assumption
    knock = assess(job(visa="CHECK", knockout_question="Are you authorized to work in Germany?"), rules, "needs_sponsorship")
    assert knock.klass == APPLY_NOW                            # the recorded answer answers the knockout question


def test_closed_visa_route_is_skipped_whatever_the_owner_status(rules):
    assert assess(job(visa="CLOSED"), rules, "confirmed_right_to_work").klass == SKIP


def test_eligibility_state_table():
    assert eligibility_state("CLOSED", "confirmed_right_to_work") == "closed"
    assert eligibility_state("CHECK", "confirmed_right_to_work") == "eligible"
    assert eligibility_state("OPEN", "needs_sponsorship") == "route_open"
    assert eligibility_state("CHECK", "needs_sponsorship") == "unconfirmed"
    assert eligibility_state("OPEN", "unknown") == "unconfirmed"


def test_unverified_evidence_is_never_the_interview_pick(rules):
    # n8n and AI Video Pipeline cover integration and prototyping; they must not be picked.
    a = assess(job(description=CUSTOMER + " Integrate with n8n workflows and video prototypes."), rules, "confirmed_right_to_work")
    assert "n8n" not in a.project and "Video" not in a.project
    assert any("[unverified]" in e for e in a.evidence)


def test_claim_limit_comes_with_the_pick(rules):
    a = assess(job(), rules, "confirmed_right_to_work")
    assert a.project
    assert a.claim_limit


def test_score_is_between_zero_and_one(rules):
    s, _ = rules.score(CUSTOMER * 50)
    assert 0 <= s <= 1


# The Europe view.

def test_country_is_taken_from_location_when_the_code_is_missing():
    assert sb.job_country({"country": "", "location_raw": "Berlin, Germany"}) == "DE"
    assert sb.job_country({"country": "fr", "location_raw": ""}) == "FR"
    assert sb.job_country({"country": "", "location_raw": "Remote"}) == ""


def test_same_role_in_two_cities_is_one_row(rules):
    a = assess(job(), rules, "confirmed_right_to_work")
    pairs = [(job(id="a", location_raw="Munich"), a), (job(id="b", location_raw="Hamburg"), a)]
    rows = sb._merge_same_role(pairs)
    assert len(rows) == 1
    assert rows[0][2] == 1


def test_render_has_no_em_dash_and_shows_every_qualifying_job(tmp_path, rules, monkeypatch):
    monkeypatch.setattr(config, "eligibility_status", lambda: {"DE": "unknown"})   # a market still unknown
    jobs = [job(id=f"x{i}", title=f"Implementation Manager {i}", company=f"Co{i}",
                description=CUSTOMER + " \u2014 a dash from the posting.") for i in range(20)]
    (tmp_path / "site_jobs.jsonl").write_text("\n".join(json.dumps(j) for j in jobs), encoding="utf-8")
    result = sb.build(tmp_path, today="2026-11-15", rules=rules)
    text = sb.render(result)
    assert "\u2014" not in text
    assert rules.max_shown is None  # no cap configured
    assert text.count("\n## ") == 21  # twenty jobs plus the "## Checks" section
    assert "assumes you need a visa route" in text   # the assumption for unknown markets is said plainly


def test_write_creates_the_daily_file(tmp_path):
    (tmp_path / "site_jobs.jsonl").write_text(json.dumps(job(id="z")) + "\n", encoding="utf-8")
    res = sb.write(tmp_path, today="2026-11-15")
    out = tmp_path / sb.OUT_NAME
    assert out.exists()
    assert res["pool"] == 1


def test_unknown_market_uses_the_configured_cautious_assumption(tmp_path, rules, monkeypatch):
    monkeypatch.setattr(config, "eligibility_status", lambda: {})   # every market unknown
    assert config.eligibility_assumption() == "needs_sponsorship"
    jobs = [job(id="open", title="Implementation Manager", company="A", visa="OPEN"),
            job(id="check", title="Implementation Consultant", company="B", visa="CHECK")]
    by_id = {j["id"]: a for j, a in sb.view(jobs, rules=rules)["assessed"]}
    assert by_id["open"].klass == APPLY_NOW       # a route is open on the posting
    assert "assumed" in " ".join(by_id["open"].reasons)
    assert by_id["check"].klass == REVIEW          # no route shown: never APPLY NOW on an assumption
    assert any("sponsorship" in q for q in by_id["check"].questions)


def test_rows_hide_decided_jobs_and_filter_by_country(rules):
    jobs = [job(id="a", company="A", visa="OPEN"), job(id="b", company="B", visa="OPEN", country="FR")]
    v = sb.view(jobs, rules=rules)
    assert [j["id"] for j, _, _ in sb.rows(v["assessed"], rules, hidden={"a"})] == ["b"]
    assert [j["id"] for j, _, _ in sb.rows(v["assessed"], rules, country="DE")] == ["a"]


# Relevance fixes from the first real run (15 Nov 2026): these titles were shown and should not have been.

@pytest.mark.parametrize("title", ["HR Operations Manager", "M&A Counsel", "International SOX Compliance Analyst",
                                   "Product Designer", "Employee Experience Manager"])
def test_another_profession_is_skipped_even_with_matching_words(rules, title):
    a = assess(job(title=title), rules, "confirmed_right_to_work")
    assert a.klass == SKIP and "another profession" in a.reasons[-1]


@pytest.mark.parametrize("title", ["AI Scientist - Agentic Engineering", "Research Engineer - Tokenizer & Protocols",
                                   "AI Phone - Android / AOSP Engineer", "QA Engineer", "RAI Robot Learning Engineer"])
def test_research_and_device_titles_are_technical_stretch(rules, title):
    assert assess(job(title=title), rules, "confirmed_right_to_work").klass == STRETCH


@pytest.mark.parametrize("title", ["AI Deployment Strategist, Science - EMEA", "Chief of Staff", "Thrive Implementation Lead",
                                   "AI Onboarding Specialist", "Legal AI Implementation Consultant"[6:]])
def test_target_titles_are_not_caught_by_the_new_lists(rules, title):
    # never dropped by the exclusion lists; a level word ("Lead", "Chief") may move it to REVIEW, still shown
    assert assess(job(title=title), rules, "confirmed_right_to_work").klass in (APPLY_NOW, REVIEW)


def test_same_employer_spelled_two_ways_is_one_row(rules):
    a = assess(job(), rules, "confirmed_right_to_work")
    pairs = [(job(id="a", company="Mistral AI"), a), (job(id="b", company="Mistral.ai"), a)]
    assert len(sb._merge_same_role(pairs)) == 1


def test_senior_title_is_a_gap_not_a_drop(rules):
    a = assess(job(seniority="senior"), rules, "confirmed_right_to_work")
    assert a.klass == REVIEW and any("senior" in g for g in a.gaps)    # shown for review, never dropped


def test_a_senior_level_moves_apply_now_to_review_and_never_hides_the_job(rules):
    senior = assess(job(title="Senior Solutions Engineer"), rules, "confirmed_right_to_work")
    assert senior.klass == REVIEW and senior.level == "senior"
    assert any(r.startswith("level reads senior") and "never blocks" in r for r in senior.reasons)
    assert assess(job(years_asked=8), rules, "confirmed_right_to_work").klass == REVIEW
    early = assess(job(title="Solutions Associate"), rules, "confirmed_right_to_work")
    assert early.klass == APPLY_NOW and early.level == "early-career"


def test_entry_level_roles_sort_first_inside_a_class(rules):
    jobs = [job(id="a", title="Solutions Engineer"), job(id="b", title="Solutions Associate"),
            job(id="c", title="Senior Solutions Engineer")]
    assessed = [(j, assess(j, rules, "confirmed_right_to_work")) for j in jobs]
    ids = [j["id"] for j, _, _ in sb.rows(assessed, rules, classes=(APPLY_NOW, REVIEW))]
    assert ids.index("b") < ids.index("a")


def test_an_entry_level_ai_deployment_role_needs_only_the_review_line(rules):
    # A real posting, 8 Dec 2026: the company introduction filled the 1,500-character cut,
    # so the duties scored below the APPLY NOW line; the title and level still say it is the owner's first target.
    short = "Work with clients on AI deployment: build prototypes and demos and drive adoption."
    a = assess(job(title="Deployment Strategist I", description=short, years_asked=2), rules, "confirmed_right_to_work")
    assert a.klass == APPLY_NOW and a.level == "early-career"
    assert any(r.startswith("target role (title: deployment strategist") for r in a.reasons)
    weak = assess(job(title="Deployment Strategist I", description="AI deployment: build prototypes, demos and pilots.", years_asked=2),
                  rules, "confirmed_right_to_work")
    assert rules.review_min <= weak.desired_score < 0.30 and weak.klass == APPLY_NOW
    assert any(r.startswith("entry-level F1") for r in weak.reasons)
    assert not any(r.startswith("match below the APPLY NOW line") for r in a.reasons)
    senior = assess(job(title="Deployment Strategist II", description=short, years_asked=5), rules, "confirmed_right_to_work")
    assert senior.klass == REVIEW                                     # a senior level never takes this path
    unknown = assess(job(title="Deployment Strategist I", description=short, years_asked=2), rules, "unknown")
    assert unknown.klass != APPLY_NOW                                 # eligibility still comes first


def test_an_entry_level_role_in_the_first_family_is_listed_before_a_better_scoring_other_role(rules):
    short = "Work with clients on AI deployment: build prototypes and demos and drive adoption."
    jobs = [job(id="other", title="Junior Implementation Consultant"),
            job(id="target", title="Associate AI Deployment Strategist", description=short)]
    assessed = [(j, assess(j, rules, "confirmed_right_to_work")) for j in jobs]
    a = {j["id"]: x for j, x in assessed}
    assert a["target"].first_target and not a["other"].first_target
    assert a["target"].desired_score < a["other"].desired_score
    assert [j["id"] for j, _, _ in sb.rows(assessed, rules)] == ["target", "other"]
    assert not assess(job(title="Senior AI Deployment Strategist"), rules, "confirmed_right_to_work").first_target


# Faults found on the live list, 30 Dec 2026.

def test_a_market_kept_apart_is_not_apply_now_without_a_route(rules):
    us = assess(job(country="US"), rules, "needs_sponsorship")
    assert us.klass == REVIEW and any("kept apart" in r for r in us.reasons)
    assert assess(job(country="US", visa="OPEN"), rules, "needs_sponsorship").klass == APPLY_NOW
    assert assess(job(country="CA"), rules, "needs_sponsorship").klass == APPLY_NOW


def test_the_stored_score_is_the_score_shown(rules):
    cut = job(description="We are a company with a long introduction.", fit_score=0.6)
    a = assess(cut, rules, "confirmed_right_to_work")
    assert a.desired_score == 0.6 and a.klass == APPLY_NOW and "longer stored text" in a.reasons[0]


def test_ai_triage_no_and_apply_now_are_never_shown_together(rules):
    a = assess(job(ai_verdict="no"), rules, "confirmed_right_to_work")
    assert a.klass == REVIEW and any("hard requirement" in q for q in a.questions)
    assert assess(job(ai_verdict="maybe"), rules, "confirmed_right_to_work").klass == APPLY_NOW


def test_a_role_has_one_class_in_one_country():
    jobs = [job(id="board", company="examplerobotics", title="AI Solutions Engineer (f/m/d)"),
            job(id="feed", company="Example Robotics SE", title="AI Solutions Engineer", description=CUSTOMER[:90], fit_score=0.26)]
    v = sb.view(jobs)
    assert {a.klass for _, a in v["assessed"]} == {APPLY_NOW, REVIEW}
    assert [(j["id"], extra) for j, _, extra in sb.rows(v["assessed"], v["rules"])] == [("board", 0)]
    assert sb.rows(v["assessed"], v["rules"], classes=(REVIEW,)) == []


def test_a_role_applied_to_does_not_come_back_under_another_id():
    from jobcopilot.site import store

    jobs = [job(id="feed", company="Example Robotics SE", title="AI Solutions Engineer"),
            job(id="paris", company="examplerobotics", title="AI Solutions Engineer (f/m/d)", country="FR"),
            job(id="other", company="Example Robotics SE", title="Data Analyst"),
            job(id="refused", title="Consultant"), job(id="refused_twin", title="Consultant"),
            job(id="refused_fr", title="Consultant", country="FR")]
    events = [{"type": "applied", "job_id": "closed", "payload": {"company": "examplerobotics", "title": "AI Solutions Engineer (f/m/d)"}},
              {"type": "skipped", "job_id": "refused", "payload": {}}]
    assert store.hidden_jobs(jobs, events, {}) == {"closed", "feed", "paris", "refused", "refused_twin"}
    # an application taken back (saved afterwards) hides nothing
    undone = events[:1] + [{"type": "saved", "job_id": "closed", "payload": {}}]
    assert store.hidden_jobs(jobs, undone, {}) == set()


# The kind of role decides first, the words second (30 Dec 2026). Titles are from that day's live list.

@pytest.mark.parametrize("title", ["Solar PV Electrician", "Mechanical Engineer - Radar", "Avionics Technician (m/f/d)",
    "Enterprise Account Executive - Utilities", "Engineering Manager - Data Platform (m/f/d)", "Working Student - AI Enablement (f/m/d)",
    "Solutions Consultant (Italian-speaking)", "Strategist, Agent Development (Swedish speaking)", "SAP SD Consultant with German",
    "Customer Education Specialist (German/English)", "UX/UI Designer"])
def test_a_wordy_posting_for_another_kind_of_job_is_skipped(rules, title):
    assert assess(job(title=title), rules, "confirmed_right_to_work").klass == SKIP


@pytest.mark.parametrize("title", ["Regional Key Account - Comercial", "Collections Analyst 1", "Logistics Sustainability Specialist",
    "SAP IBP Consultant", "Workday Implementation Specialist", "Systems Integration Engineer", "Forward Deployed Banker, Paris",
    "Product Manager", "Business Development Manager"])
def test_words_alone_or_a_specialist_title_never_reach_apply_now(rules, title):
    a = assess(job(title=title), rules, "confirmed_right_to_work")
    assert a.klass == REVIEW and any("the title" in r for r in a.reasons)


@pytest.mark.parametrize("title", ["Deployment Strategist | Remote | Europe", "Solutions Consultant, Mid-Market, Nordics",
    "AI Transformation Consultant", "Agentic Strategy Associate", "Digital Adoption Specialist (f/m/d)", "Value Engineering (all genders)",
    "Business Process & Automation Analyst", "Onboarding Specialist", "Integration Engineer (Client-Facing)", "AI & Analytics FDE",
    "Business Analyst - KYC"])
def test_the_wanted_roles_reach_apply_now(rules, title):
    assert assess(job(title=title), rules, "confirmed_right_to_work").klass == APPLY_NOW


def test_a_clear_target_title_needs_two_words_less_than_another_role(rules):
    just_under = "Discovery, prototypes and demos, and onboarding."
    target = assess(job(title="Deployment Strategist", description=just_under), rules, "confirmed_right_to_work")
    other = assess(job(title="Business Analyst", description=just_under), rules, "confirmed_right_to_work")
    assert 0.30 <= target.desired_score < rules.apply_min and target.klass == APPLY_NOW
    assert other.desired_score < rules.apply_min and other.klass == REVIEW


def test_a_language_below_the_level_asked_is_a_question_not_apply_now(rules):
    for kw in ({"languages_required": ["de:professional"]}, {"language": "nl"}):
        a = assess(job(**kw), rules, "confirmed_right_to_work")
        assert a.klass == REVIEW and any(q.startswith("language: ") for q in a.questions)
    assert assess(job(language="en", languages_required=["en:fluent", "de:basic"]), rules, "confirmed_right_to_work").klass == APPLY_NOW


def test_a_coding_heavy_role_stays_but_comes_after_the_others_of_its_level(rules):
    jobs = [job(id="code", title="Forward Deployed Engineer", coding_asked=4, fit_score=0.9), job(id="plain", title="Solutions Consultant")]
    assessed = [(j, assess(j, rules, "confirmed_right_to_work")) for j in jobs]
    assert {a.klass for _, a in assessed} == {APPLY_NOW}
    assert [j["id"] for j, _, _ in sb.rows(assessed, rules)] == ["plain", "code"]
    assert any("software engineering" in q for q in assessed[0][1].questions)


def test_a_thin_posting_keeps_an_ambiguous_title_in_review_and_drops_one_no_family_names(rules):
    thin = "Discovery and onboarding with stakeholders. Demos."
    kept = assess(job(title="Technical Customer Success Manager", description=thin), rules, "confirmed_right_to_work")
    dropped = assess(job(title="Employer Benefits Coordinator", description=thin), rules, "confirmed_right_to_work")
    assert rules.review_min <= kept.desired_score < rules.apply_min
    assert (kept.klass, dropped.klass) == (REVIEW, SKIP)
