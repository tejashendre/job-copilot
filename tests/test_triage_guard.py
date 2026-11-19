"""S2 soft-requirement guard and offline re-score. Offline: no provider is called."""

import json

import pytest

from jobcopilot.match import s2run, triage


def req(text, kind="hard", status="HARD-MISSING"):
    return {"text": text, "kind": kind, "status": status}


@pytest.mark.parametrize("text", [
    "6+ years experience",  # the Asana posting that S2 blocked on 18 Nov 2026
    "3-5 years of B2B SaaS sales",
    "10 yrs in consulting",
    "Several years in a customer-facing role",
    "Bachelor's degree in Computer Science",
    "Master's in Engineering",
    "PhD in Machine Learning",
    "MBA preferred",
    "Experience with Salesforce is a plus",
    "Nice-to-have: Kubernetes",
    "Ideally prior startup experience",
    "Python knowledge desirable",
])
def test_soft_items_marked_hard_no_longer_block(text):
    out = triage.guard([req(text)])
    assert out[0]["kind"] == "soft" and out[0]["guard"].startswith("soft: ")
    assert triage.verdict([req(text)]) == "apply"


@pytest.mark.parametrize("text", [
    "Must have the right to work in the US",
    "Authorized to work in Germany without sponsorship",
    "EU citizenship",
    "Active security clearance",
    "Fluent German (C1)",
    "Native-level Japanese",
    "Licensed attorney with bar admission",
    "5+ years experience and a valid work permit",  # legal need wins over the years rule
    "Bachelor's degree and fluent French",
])
def test_legal_language_licence_needs_stay_hard(text):
    out = triage.guard([req(text)])
    assert out[0]["kind"] == "hard" and "guard" not in out[0]
    assert triage.verdict([req(text)]) == "no"


def test_core_skill_without_soft_wording_stays_hard():
    # A core skill the model calls hard is left to the model: the guard only removes soft wording.
    assert triage.verdict([req("Production Kubernetes operations")]) == "no"
    assert triage.verdict([req("SQL", status="BRIDGEABLE")]) == "maybe"


def test_guard_leaves_soft_and_does_not_mutate_input():
    reqs = [req("6+ years experience"), req("Sales", kind="soft", status="PROVEN")]
    out = triage.guard(reqs)
    assert reqs[0]["kind"] == "hard"  # input untouched
    assert out[1] == reqs[1]


def test_rescore_rewrites_verdicts_and_scores_labels(tmp_path):
    rows = [
        {"id": "asana", "requirements": [req("6+ years experience")], "verdict": "no"},
        {"id": "de", "requirements": [req("Fluent German")], "verdict": "no"},
        {"id": "ok", "requirements": [req("Sales", status="PROVEN")], "verdict": "apply"},
    ]
    (tmp_path / "s2.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    labels = {"asana": "maybe", "de": "no", "ok": "apply"}
    out = s2run.rescore(tmp_path, labels, [])
    assert out["stored"] == 3 and out["requirements_guarded"] == 1
    assert out["verdict_changes"] == {"no -> apply": 1}
    assert (out["no_before"], out["no_after"]) == (2, 1)
    assert out["labels_before"]["fitting_blocked"] == 1 and out["labels_after"]["fitting_blocked"] == 0
    saved = {json.loads(line)["id"]: json.loads(line) for line in (tmp_path / "s2.jsonl").read_text().splitlines()}
    assert saved["asana"]["verdict"] == "apply" and saved["asana"]["requirements"][0]["guard"] == "soft: years"
    assert s2run.rescore(tmp_path)["verdict_changes"] == {}  # idempotent


def test_rescore_without_file(tmp_path):
    assert s2run.rescore(tmp_path)["stored"] == 0
    assert not (tmp_path / "s2.jsonl").exists()
