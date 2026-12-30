"""Family views on the shortlist (slice F.3). Offline."""

import json

import pytest

from jobcopilot.match.families import Family
from jobcopilot.shortlist import focus as fv
from jobcopilot.shortlist.rules import APPLY_NOW, SKIP, Assessment


def a(i, klass=APPLY_NOW, eligibility="eligible", score=1.0):
    return Assessment(job_id=i, klass=klass, desired_score=score, groups={}, tech_hits=0, eligibility=eligibility)


FAMS = {"f1": Family("F1", "title says ai deployment", level="senior"),
        "f3": Family("F3", "title says strategy analyst", level="early-career"),
        "f3ai": Family("F3", "title says strategy consultant", ai_intensity=2),
        "f4sen": Family("F4", "title says operations manager", level="senior", ai_intensity=1),
        "rev": Family("REVIEW", "a tie"), "none": Family("NONE", "no evidence"), "out": Family("OUT", "sales")}


def test_keep_employment_now_and_direct_ai():
    now = {k for k, f in FAMS.items() if fv.keep(f, "now")}
    ai = {k for k, f in FAMS.items() if fv.keep(f, "ai")}
    assert now == {"f3", "f3ai", "rev"}             # any family or REVIEW, never senior, never NONE or OUT
    assert ai == {"f1", "f3ai", "f4sen"}            # F1 whatever its level, others only with AI phrases


def test_rows_keep_skip_for_fit_but_never_a_closed_eligibility():
    assessed = [({"id": "f3", "title": "A", "company": "x"}, a("f3", klass=SKIP, score=0.1)),
                ({"id": "f3ai", "title": "B", "company": "y"}, a("f3ai", eligibility="closed")),
                ({"id": "rev", "title": "C", "company": "z"}, a("rev", score=2.0))]
    got = [j["id"] for j, _, _ in fv.rows(assessed, FAMS, focus="now")]
    assert got == ["rev", "f3"]                     # APPLY NOW first, the SKIP after, the closed one never
    assert [j["id"] for j, _, _ in fv.rows(assessed, FAMS, focus="now", family="F3")] == ["f3"]
    assert fv.rows(assessed, FAMS, focus="now", hidden={"rev", "f3"}) == []


def test_direct_ai_prioritises_deployment_within_each_application_class():
    assessed = [({"id": "f3ai", "title": "Consultant", "company": "X"}, a("f3ai", score=0.9)),
                ({"id": "f1", "title": "Deployment Strategist", "company": "Y"}, a("f1", score=0.6))]
    assert [j["id"] for j, _, _ in fv.rows(assessed, FAMS, focus="ai")] == ["f1", "f3ai"]
    assessed[1][1].klass = SKIP
    assert [j["id"] for j, _, _ in fv.rows(assessed, FAMS, focus="ai")] == ["f3ai", "f1"]


def test_label_names_the_family_and_its_reason():
    from jobcopilot.match import families as fam
    r = fam.rules()
    assert fv.label(FAMS["f3"], r).startswith("F3 Strategy") and "strategy analyst" in fv.label(FAMS["f3"], r)
    assert fv.label(FAMS["none"], r) == "NONE: no evidence"


pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from jobcopilot.models import Job  # noqa: E402
from jobcopilot.site.app import create_app  # noqa: E402

DUTIES = ("You will run customer discovery with stakeholders, scope AI prototypes and demos, integrate them "
          "with APIs, drive adoption and measure the business value (ROI).")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBCOPILOT_SITE_USER", "tej")
    monkeypatch.setenv("JOBCOPILOT_SITE_PASSWORD", "pw")
    monkeypatch.setenv("JOBCOPILOT_EVENTS_PATH", str(tmp_path / "events.jsonl"))
    monkeypatch.setenv("JOBCOPILOT_LABELS_PATH", str(tmp_path / "labels.csv"))
    jobs = [Job(id=i, ats="greenhouse", board=f"b{i}", external_id=i, company=f"Co {i}", title=t, url=f"https://x/{i}",
                visa="OPEN", s0_pass=True, country="DE", location_raw="Berlin", description=DUTIES,
                first_seen="2026-11-10T00:00:00Z", **kw)
            for i, t, kw in (("impl", "Implementation Manager", {}), ("sen", "Implementation Manager", {"seniority": "senior"}),
                             ("cook", "Head Chef", {}))]
    (tmp_path / "jobs_live.jsonl").write_text("\n".join(json.dumps(j.to_dict()) for j in jobs), encoding="utf-8")
    return TestClient(create_app(tmp_path))


def test_site_family_views(client):
    plain = client.get("/shortlist", auth=("tej", "pw")).text
    assert "Employment Now" in plain and "Direct AI Career" in plain and "<strong>Family:</strong> F2" in plain
    now = client.get("/shortlist?focus=now", auth=("tej", "pw")).text
    assert "Co impl" in now and "Co sen" not in now and "Co cook" not in now and "Every family" in now
    ai = client.get("/shortlist?focus=ai", auth=("tej", "pw")).text
    assert "Co impl" in ai and "Co sen" in ai
    assert "Co impl" not in client.get("/shortlist?focus=now&family=F3", auth=("tej", "pw")).text
    assert client.get("/shortlist?focus=bogus&family=x", auth=("tej", "pw")).status_code == 200
