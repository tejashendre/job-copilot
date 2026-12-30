import json

from jobcopilot.logger import gaps, load_events, market_fit_map, pipeline, what_works
from jobcopilot.models import Event, Job


def ev(t, jid="", **p):
    return Event(ts="2026-10-01T00:00:00Z", type=t, job_id=jid, payload=p)


def job(i, **kw):
    base = dict(id=i, ats="greenhouse", board="b", external_id=i, company="c", title="Data Engineer", url="u",
                s0_pass=True, s1_score=0.5, first_seen="2026-10-05")
    base.update(kw)
    return Job(**base)


def test_load_events_skips_bad_lines(tmp_path):
    p = tmp_path / "events.jsonl"
    p.write_text(json.dumps({"ts": "t", "type": "seen", "job_id": "a"}) + "\nnot json\n\n{}\n")
    assert [e.job_id for e in load_events(p)] == ["a"]
    assert load_events(tmp_path / "missing.jsonl") == []


def test_pipeline_counts_furthest_stage():
    r = pipeline([ev("shown", "a"), ev("applied", "a"), ev("replied", "a"), ev("shown", "b"), ev("skipped", "b"),
                  ev("rejected", "c", stage="screen"), ev("applied", "c")])
    assert r["stages"]["replied"] == 1 and r["stages"]["skipped"] == 1 and r["stages"]["applied"] == 1
    assert r["rejected"] == 1 and r["rejected_by_stage"] == {"screen": 1} and r["jobs"] == 3


def test_gaps_ranks_recurring_and_ignores_have():
    jobs = [job("1", s1_score=0.9, skills=["sql", "dbt"], languages_required=["fr:fluent"], years_asked=5),
            job("2", s1_score=0.8, skills=["sql"], languages_required=["de:fluent"], years_asked=5),
            job("3", s1_score=0.1, skills=["rust"]), job("4", s0_pass=False, skills=["cobol"])]
    r = gaps(jobs, [ev("gap_found", gap="dbt")], top=2, have_languages=["de"])
    assert r["best_matches"] == 2
    assert r["missing_skills"][0] == ("sql", 2) and ("rust", 1) not in r["missing_skills"]
    assert r["missing_languages"] == [("fr:fluent", 1)]
    assert r["years_asked"] == [(5, 2)] and r["logged_gaps"] == [("dbt", 1)]
    assert gaps(jobs, top=2, have_skills=["SQL"])["missing_skills"] == [("dbt", 1)]


def test_what_works_rates_and_proposals():
    events = [ev("applied", "a", channel="portal", angle="x"), ev("replied", "a"), ev("applied", "b", channel="portal"),
              ev("contacted", "c", channel="email", country="NL")] + [ev("skipped", str(i), reason="onsite") for i in range(3)]
    r = what_works(events, [job("a", country="DE"), job("b", country="DE")])
    assert r["attempts"] == 3
    assert r["country"]["DE"] == {"n": 2, "replied": 1, "interview": 0, "reply_rate": 0.5}
    assert r["channel"]["portal"]["n"] == 2 and r["angle"]["unknown"]["n"] == 2
    assert r["proposed_rules"] == [("onsite", 3)]


def test_market_fit_map_weekly_by_family_and_visa():
    jobs = [job("1", visa="OPEN", s1_score=0.9), job("2", visa="CHECK", s1_score=0.9, title="Data Engineer (Paris)"),
            job("3", visa="OPEN", s1_score=0.9, first_seen="2026-10-12"), job("4", s1_score=0.01),
            job("5", first_seen="", s1_score=0.9), job("6", s0_pass=False, s1_score=1.0)]
    r = market_fit_map(jobs, strong_score=0.5)
    wk = r["weeks"]["2026-W41"]
    assert wk["families"] == {"data engineer": {"OPEN": 1, "CHECK": 1}}
    assert r["weeks"]["2026-W42"]["change"] == {"data engineer": -1}
    assert market_fit_map([])["weeks"] == {}
    assert market_fit_map(jobs)["strong_score"] > 0
