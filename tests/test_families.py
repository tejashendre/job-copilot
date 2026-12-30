"""Slice F.1: primary job families in shadow mode. Offline; no provider, no network."""

import csv
import json
from pathlib import Path

import pytest

from jobcopilot.match import families as fam
from jobcopilot.match import family_shadow

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("title, duties, family", [
    # the ambiguous titles of the brief: duties decide where the title alone cannot
    ("Business Analyst", "Map business processes, root cause analysis, SOPs and operational efficiency.", "F4"),
    ("Business Analyst", "Write SQL, build Tableau dashboards and KPIs reporting for leadership.", "F7"),
    ("AI Solutions Consultant", "Work with customers on AI use cases and deploy AI agents.", "F1"),
    ("Forward Deployed Engineer", "Embed with customer teams and deploy AI.", "F1"),
    ("Generative AI Implementation Specialist", "Scope customer workflows and run production pilots.", "F1"),
    ("LLM Deployment Consultant", "Configure customer systems and lead onboarding.", "F1"),
    ("Customer Delivery Associate", "Deploy copilots, configure AI agents and lead agent rollout.", "F1"),
    ("Product Analyst", "Product analytics, A/B tests, experimentation and feature adoption.", "F5"),
    ("Strategy & Operations Associate", "Strategic initiatives, business case and recommendations to leadership.", "F3"),
    ("Strategy & Operations Associate", "Process improvement, SOPs, operating rhythm, cross-functional execution.", "F4"),
    ("Partner Operations Specialist", "Partner onboarding, CRM hygiene in Salesforce, partner enablement.", "F6"),
    ("Customer Success Engineer", "Technical onboarding and integrations for customers.", "F2"),
    ("Research Associate", "Company research, private markets data, company profiles and due diligence.", "F8"),
    ("PMO Analyst", "Maintain project plans, RAID log, status reports and governance.", "F9"),
    ("Solutions Engineering Lead", "Presales and technical demos.", "F2"),
])
def test_primary_family(title, duties, family):
    assert fam.classify(title, duties).primary == family


@pytest.mark.parametrize("title, duties", [
    ("Engineering Manager", "Lead AI engineers building LLM features."),     # AI words do not make it F1
    ("Manager, Engineering", "Deploy AI with customers."),
    ("Senior SDET", "Test automation for our AI platform."),
    ("Research Scientist, LLMs", "Model training and evaluation."),
    ("Data Annotator", "Label AI training data."),
    ("Content Writer", "Write AI blog posts."),
    ("Technical Account Executive", "Consultative selling of AI."),
])
def test_excluded_titles_are_out_with_a_reason(title, duties):
    f = fam.classify(title, duties)
    assert f.primary == fam.OUT and f.reason


def test_consultative_presales_is_not_caught_by_the_sales_exclusion():
    for title in ("Presales Consultant", "Sales Engineer", "Solutions Consultant"):
        assert fam.classify(title, "Technical discovery and product demos.").primary == "F2"


def test_lab_research_associate_is_not_market_research():
    # an ambiguous title counts only with a duty of the same family
    assert fam.classify("Research Associate", "Run PCR assays and cell culture in the lab.").primary == fam.NONE


def test_ties_with_evidence_go_to_review_and_thin_evidence_to_none():
    tie = fam.classify("Analyst", "Market research and competitive analysis; SQL dashboards and reporting.")
    assert tie.primary in (fam.REVIEW, "F7", "F8")
    weak = fam.classify("Senior Mechatronics Engineer", "Work with stakeholders on strategy.")
    assert weak.primary == fam.NONE and weak.reason.startswith("weak evidence")


def test_level_needs_evidence_and_never_reads_a_missing_senior_as_junior():
    assert fam.classify("Implementation Consultant", "Onboarding.").level == "unstated"
    assert fam.classify("Implementation Consultant", "Onboarding.", seniority="senior").level == "senior"
    assert fam.classify("Implementation Consultant", "Onboarding.", years=7).level == "senior"
    assert fam.classify("Implementation Consultant", "Onboarding.", years=1).level == "early-career"
    assert fam.classify("Business Operations Associate", "SOPs.").level == "early-career"
    assert fam.classify("Associate Director, Strategy", "x", seniority="executive").level == "senior"


def test_ai_intensity_is_separate_from_the_family():
    plain = fam.classify("Project Manager", "Project plans, milestones and governance.")
    ai = fam.classify("Project Manager", "Project plans, milestones and governance for our generative AI rollout.")
    assert plain.primary == ai.primary == "F9"
    assert plain.ai_intensity == 0 and ai.ai_intensity >= 1


def test_config_holds_nine_families_and_no_code_lists():
    raw = json.loads(json.dumps(__import__("jobcopilot.config", fromlist=["x"]).role_families()))
    assert sorted(raw["families"]) == [f"F{i}" for i in range(1, 10)]
    src = (ROOT / "jobcopilot/match/families.py").read_text(encoding="utf-8")
    assert "forward deployed" not in src.lower() and "business analyst" not in src.lower()


def test_review_file_covers_all_families_and_the_ambiguous_titles():
    with open(ROOT / "config/family_labels.csv", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    proposed = {r["proposed_family"] for r in rows}
    assert {f"F{i}" for i in range(1, 10)} <= proposed
    titles = " | ".join(r["title"].lower() for r in rows)
    for t in ("business analyst", "forward deployed", "product analyst", "customer success engineer",
              "research associate", "pmo", "engineering manager"):
        assert t in titles
    assert all(r["reviewed_family"] == "" for r in rows)   # proposals only; the owner reviews them


def _site(tmp_path, rows):
    (tmp_path / "site_jobs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def _row(i, title, desc, **kw):
    base = {"id": i, "ats": "greenhouse", "board": "b", "title": title, "company": f"Co {i}", "country": "DE",
            "visa": "OPEN", "description": desc, "location_raw": "Berlin", "remote": "", "url": f"https://x/{i}",
            "first_seen": "2026-11-18T05:00:00+00:00"}
    base.update(kw)
    return base


def test_shadow_run_reports_and_changes_nothing(tmp_path):
    _site(tmp_path, [
        _row("pmo", "PMO Analyst", "Project plans, RAID log, status reports and governance."),
        _row("em", "Engineering Manager", "Run customer discovery and deploy AI prototypes with stakeholders."),
        _row("in", "Research Analyst", "Market research, company profiles and due diligence.", country="IN",
             location_raw="Mumbai, IN"),
    ])
    before = (tmp_path / "site_jobs.jsonl").read_bytes()
    labels = tmp_path / "labels.csv"
    with open(labels, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=family_shadow.LABEL_FIELDS)
        w.writeheader()
        w.writerow({"job_id": "pmo", "reviewed_family": "F9"})
        w.writerow({"job_id": "in", "reviewed_family": "F7"})
    report = family_shadow.run(tmp_path, labels_path=labels)
    assert (tmp_path / "site_jobs.jsonl").read_bytes() == before
    assert report["coverage"]["F9"]["europe"] == 1 and report["coverage"]["F8"]["india"] == 1
    assert report["coverage"][fam.OUT]["europe"] == 1
    assert report["accuracy"]["scored"] == 2 and report["accuracy"]["agree"] == 1
    assert report["accuracy"]["confusion"] == {"F7 -> F8": 1}
    for name in ("families_shadow.json", "families_shadow.md", "family_review_sample.csv"):
        assert (tmp_path / name).exists()


def test_accuracy_is_not_measured_without_reviews():
    assert family_shadow.accuracy({}, {"a": "F1"})["accuracy"] is None


def test_shadow_counts_dropped_records_by_family_when_the_working_file_exists(tmp_path):
    _site(tmp_path, [])
    rows = [{"id": "1", "title": "Market Research Analyst", "status": "live", "s0_pass": False,
             "s0_reason": "low_rank: none of the desired work"},
            {"id": "2", "title": "Senior Software Engineer", "status": "live", "s0_pass": False, "s0_reason": "engineering: x"},
            {"id": "3", "title": "PMO Analyst", "status": "live", "s0_pass": True}]
    (tmp_path / "jobs_live.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    dropped = family_shadow.run(tmp_path)["dropped_before_classification"]
    assert dropped == {"engineering": {fam.OUT: 1}, "low_rank": {"F8": 1}}


def test_a_phrase_never_spans_the_title_and_the_posting():
    """Slice F.2 matches phrases as word runs; a run must not join the title's last word to the posting's first,
    exactly as the boundary regex of F.1 did not."""
    f = fam.classify("Senior Market", "Research for the team.")
    assert "market research" not in sum(f.duty_hits.values(), []) and "market research" not in sum(f.title_hits.values(), [])
    index = {"c++": ["c++"], "data": ["data analyst", "data science"]}
    assert fam.found_phrases(fam.normalise("C++ / Data-Analyst"), index) == {"c++", "data analyst"}


def test_memo_classifies_a_repeated_posting_once_with_the_same_answer():
    memo = fam.Memo()
    args = ("Market Research Analyst", "Market research, competitive analysis and industry research for clients.")
    first = memo.primary(*args)
    assert memo.primary(*args) == first == fam.classify(*args).primary and memo.repeats == 1
    assert memo.primary(args[0], args[1], seniority="senior") == first and memo.repeats == 1   # other key


def test_level_reads_wider_titles_and_the_posting_wording():
    assert fam.classify("Applied AI Architect", "Customers.").level == "senior"          # title word, no "Senior"
    assert fam.classify("Sales Representative", "Customers.").level == "early-career"
    assert fam.classify("Assistant Vice President", "x").level != "early-career"      # "assistant" is not entry
    lead = fam.classify("Deployment Specialist", "You will provide technical leadership and manage a team.")
    assert lead.level == "senior" and "technical leadership" in lead.level_reason
    grad = fam.classify("Deployment Specialist", "Ideal for a recent graduate: you will learn from the team.")
    assert grad.level == "early-career" and grad.level_reason.startswith("posting says")
    tie = fam.classify("Deployment Specialist", "A recent graduate with a proven track record.")
    assert tie.level == "unstated"                                                    # one each way: no verdict
    assert fam.classify("Business Associate", "technical leadership").level == "early-career"   # the title decides first
