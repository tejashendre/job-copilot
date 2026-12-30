"""Slice T.4: India, the one market with confirmed right to work, reaches the site and the shortlist."""

from jobcopilot.collect import publish
from jobcopilot.models import Job
from jobcopilot.shortlist import build as sb
from jobcopilot.shortlist.rules import APPLY_NOW, REVIEW

DUTIES = ("You will run customer discovery with stakeholders, scope AI prototypes and demos, integrate them "
          "with APIs, drive adoption and measure the business value (ROI).")


def row(i, **kw):
    base = {"id": i, "ats": "greenhouse", "board": f"b{i}", "title": "AI Deployment Strategist", "company": f"Co {i}",
            "country": "IN", "visa": "CHECK", "description": DUTIES, "location_raw": "Bengaluru, IN", "remote": "",
            "url": f"https://x/{i}", "first_seen": "2026-11-18T05:00:00+00:00"}
    base.update(kw)
    return base


JOBS = [row("in"), row("in_remote", country="", location_raw="India Remote", remote="remote"),
        row("de", country="DE", location_raw="Berlin"), row("us", country="US", location_raw="Austin, TX")]


def test_india_has_its_own_view_and_is_part_of_all():
    # Before T.4 an IN job was in no view at all, "all" included.
    assert {j["id"] for j in sb.market_jobs(JOBS, "india")} == {"in", "in_remote"}
    assert {"in", "in_remote"} <= {j["id"] for j in sb.market_jobs(JOBS, "all")}
    assert not {"in", "in_remote"} & {j["id"] for j in sb.market_jobs(JOBS, "europe")}


def test_india_job_is_apply_now_without_a_visa_route_where_europe_is_review(monkeypatch):
    from jobcopilot import config
    monkeypatch.setattr(config, "eligibility_apply_when_silent", lambda: False)   # the strict rule
    # config/eligibility.yaml: IN confirmed_right_to_work, DE needs_sponsorship. Same duties, same CHECK verdict.
    india = {j["id"]: a.klass for j, a in sb.view(JOBS, market="india")["assessed"]}
    europe = {j["id"]: a.klass for j, a in sb.view(JOBS, market="europe")["assessed"]}
    assert india == {"in": APPLY_NOW, "in_remote": APPLY_NOW}
    assert europe["de"] == REVIEW


def _job(i, **kw):
    kw.setdefault("s0_pass", True)
    kw.setdefault("visa", "CHECK")
    return Job(id=f"{i:016x}", ats="greenhouse", board="acme", external_id=str(i), company="Acme",
               title=f"Role {i}", url=f"https://example.test/{i}", **kw)


def test_india_reserve_publishes_india_jobs_the_global_list_left_out():
    us = [_job(i, visa="OPEN", s1_score=0.9, country="US", fit_score=0.5) for i in range(1, 4)]
    india = [_job(i, s1_score=0.05, country="IN", fit_score=f) for i, f in zip(range(4, 8), (0.6, 0.3, 0.05, 0.4))]
    site = publish.SiteSet(3, max_jobs_india=2, in_india=lambda j: j.country == "IN", min_fit=0.15)
    for j in us + india:
        site.add(j)
    ids = {j.external_id for j in site.jobs()}
    assert {"1", "2", "3", "4", "7"} == ids        # global three, plus the two best-fit India jobs
    assert site.india_seen == 4


def test_india_reserve_is_set_in_preferences_and_skips_indiana():
    kw = publish.reserves_from_config()
    assert kw["max_jobs_india"] == 1000
    member = kw["in_india"]
    assert member(_job(1, country="IN"))
    assert member(_job(2, country="", location_raw="Bengaluru, Karnataka, India"))
    assert not member(_job(3, country="US", location_raw="Lafayette, IN"))
    assert not member(_job(4, country="DE"))


def test_india_place_reads_remote_wordings_and_never_indiana():
    india = frozenset({"IN"})
    place = lambda loc, country="": sb.india_place({"country": country, "location_raw": loc}, india)  # noqa: E731
    assert [place(s) for s in ("India Remote", "India or EU", "Remote (India)", "Remote, Bengaluru")] == ["IN"] * 4
    assert place("Indianapolis, Indiana") == "" and place("Lafayette, IN", "US") == "" and place("Remote - EMEA") == ""
    assert sb.india_place({"country": "IN", "location_raw": "x"}, frozenset()) == ""   # India switched off
