"""S2 triage and evaluation harness (slice 3.2). Offline: the model is a fake."""

import json

from jobcopilot.ai import Provider, Router
from jobcopilot.ai.router import BATCH_REPLY
from jobcopilot.match import triage
from jobcopilot.models import Job


def job(i, title="Account Executive", desc="Sell software. 5+ years preferred. Fluent German required."):
    return Job(id=i, ats="greenhouse", board="b", external_id=i, company="Co", title=title, url="u", description=desc)


def req(text, kind, status):
    return {"text": text, "kind": kind, "status": status}


def fake_router(by_title, calls=None):
    """Replies per posting title: {title: [requirements]}."""
    def call(client, system, user):
        if calls is not None:
            calls.append((system, user))
        items = json.loads(user.removesuffix(BATCH_REPLY))
        return json.dumps({"items": [{"id": it["id"], "requirements": by_title[it["text"].split("\n")[0]]} for it in items]})
    return Router([Provider("fake", 1, 1000, call)])


def test_verdict_rules():
    assert triage.verdict([req("German", "hard", "HARD-MISSING")]) == "no"
    assert triage.verdict([req("SQL", "hard", "BRIDGEABLE")]) == "maybe"
    assert triage.verdict([req("Sales", "hard", "PROVEN"), req("Salesforce", "soft", "TRANSFERABLE")]) == "apply"
    assert triage.verdict([]) == "apply"


def test_soft_requirement_never_blocks():
    reqs = [req("10 years", "soft", "HARD-MISSING"), req("Degree", "soft", "HARD-MISSING"), req("Sales", "hard", "PROVEN")]
    assert triage.verdict(reqs) == "apply"


def test_triage_maps_results_to_job_ids_and_caches():
    calls = []
    router = fake_router({"A": [req("Sales", "hard", "PROVEN")], "B": [req("German", "hard", "HARD-MISSING")]}, calls)
    jobs = [job("1", "A"), job("2", "B")]
    out = triage.triage(router, "PROFILE TEXT", jobs)
    assert out["1"]["verdict"] == "apply" and out["2"]["verdict"] == "no"
    assert len(calls) == 1 and "PROFILE TEXT" in calls[0][0]
    triage.triage(router, "PROFILE TEXT", jobs)
    assert len(calls) == 1  # second run is served from the cache
    triage.triage(router, "OTHER PROFILE", jobs)
    assert len(calls) == 2  # a changed profile invalidates the cache


def test_invalid_status_is_rejected():
    router = fake_router({"A": [req("x", "hard", "MAYBE")]})
    assert triage.triage(router, "p", [job("1", "A")]) == {}


def test_load_labels_keeps_latest(tmp_path):
    p = tmp_path / "l.csv"
    p.write_text("job_url,label,reason,title,company,job_id,labelled_at,tags\n"
                 "u,no,r,t,c,j1,2026-10-14T11:48:09Z,\n"
                 "u,apply,r,t,c,j1,2026-10-14T11:48:16Z,\n"
                 "u,maybe,r,t,c,j2,2026-10-15T00:00:00Z,\n"
                 "u,skip,r,t,c,j3,2026-10-15T00:00:00Z,\n", encoding="utf-8")
    assert triage.load_labels(p) == {"j1": "apply", "j2": "maybe"}


def test_evaluate_counts_agreement_and_blocked_fits():
    labels = {"1": "apply", "2": "no", "3": "maybe", "4": "apply"}
    results = {"1": {"verdict": "apply"}, "2": {"verdict": "no"}, "3": {"verdict": "no"}, "9": {"verdict": "no"}}
    r = triage.evaluate(labels, results)
    assert r["scored"] == 3 and r["agree"] == 2 and r["agreement"] == 0.667
    assert r["fitting_blocked"] == 1 and r["labelled"] == 4


def test_real_labels_file_loads():
    from jobcopilot import config
    labels = triage.load_labels(config.CONFIG_DIR / "eval_labels.csv")
    assert labels and set(labels.values()) <= {"apply", "maybe", "no"}


def test_read_labels_reports_conflicts_and_evaluate_warns(tmp_path):
    p = tmp_path / "l.csv"
    p.write_text("job_url,label,reason,title,company,job_id,labelled_at,tags\n"
                 "u,no,r,t,c,j1,2026-10-14T11:48:09Z,\n"
                 "u,apply,r,t,c,j1,2026-10-14T11:48:16Z,\n"
                 "u,no,r,t,c,j2,2026-10-14T11:48:16Z,\n"
                 "u,no,r,t,c,j2,2026-10-14T12:00:00Z,\n", encoding="utf-8")
    labels, conflicted = triage.read_labels(p)
    assert labels == {"j1": "apply", "j2": "no"} and conflicted == ["j1"]
    r = triage.evaluate(labels, {"j1": {"verdict": "apply"}, "j2": {"verdict": "no"}}, conflicted)
    assert r["conflicted_labels"] == 1 and r["scored_without_conflicts"] == 1 and "need" in r["warning"]
