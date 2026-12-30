"""S2 soft-requirement guard and offline re-score. Offline: no provider is called."""

import json

import pytest

from jobcopilot.match import s2run, triage


def req(text, kind="hard", status="HARD-MISSING"):
    return {"text": text, "kind": kind, "status": status}


@pytest.mark.parametrize("text,tag", [
    ("6+ years experience", "soft: years"),  # the Asana posting that S2 blocked on 18 Nov 2026
    ("Minimum 5 years of relevant professional experience", "soft: years"),
    ("Several years of experience", "soft: years"),
    ("Bachelor's degree in Computer Science", "soft: degree"),
    ("Master's in Engineering", "soft: degree"),
    ("PhD in Machine Learning", "soft: degree"),
    ("MBA preferred", "soft: preferred"),
    ("Experience with Salesforce is a plus", "soft: preferred"),
    ("Nice-to-have: Kubernetes", "soft: preferred"),
    ("Ideally prior startup experience", "soft: preferred"),
    ("Fluent German preferred", "soft: preferred"),  # optional by the employer's own wording
])
def test_soft_items_marked_hard_no_longer_block(text, tag):
    out = triage.guard([req(text)])[0]
    assert (out["kind"], out["guard"], out["model_kind"]) == ("soft", tag, "hard")
    assert triage.verdict([req(text)]) == "apply"


@pytest.mark.parametrize("text", [
    "5 years of production Kubernetes experience",
    "3-5 years of B2B SaaS sales",
    "10 yrs in consulting",
    "4+ years building data pipelines in Python",
])
def test_years_with_a_skill_keeps_the_skill_for_review(text):
    # Review item 1: the years are softened but the skill is not lost. It stays hard; a missing skill
    # sends the job to review ("maybe") instead of a block, a bridgeable one too, a proven one applies.
    out = triage.guard([req(text)])[0]
    assert (out["kind"], out["guard"]) == ("hard", "review: years")
    assert triage.verdict([req(text)]) == "maybe"
    assert triage.verdict([req(text, status="BRIDGEABLE")]) == "maybe"
    assert triage.verdict([req(text, status="PROVEN")]) == "apply"


@pytest.mark.parametrize("text", [
    "Must have the right to work in the US",
    "Authorized to work in Germany without sponsorship",
    "EU citizenship",
    "Active security clearance",
    "Licensed attorney with bar admission",
    "Fluent German (C1)",
    "Native-level Japanese",
    "5+ years experience and a valid work permit",
    "Bachelor's degree and fluent French",
    "US citizenship preferred",  # review item 3: legal wins even over "preferred"
    "Driver's licence is a plus",
])
def test_legal_language_licence_needs_are_never_changed(text):
    out = triage.guard([req(text)])[0]
    assert out == req(text)
    assert triage.verdict([req(text)]) == "no"


def test_guard_never_hardens_and_leaves_core_skills_to_the_model():
    assert triage.guard([req("Right to work in the UK", kind="soft")])[0]["kind"] == "soft"
    assert triage.verdict([req("Production Kubernetes operations")]) == "no"
    assert triage.verdict([req("SQL", status="BRIDGEABLE")]) == "maybe"


def test_guard_is_idempotent_and_does_not_mutate_input():
    # Review item 4: running the guard on its own output gives the same output.
    reqs = [req("6+ years experience"), req("5 years of Kubernetes"), req("Sales", kind="soft", status="PROVEN"),
            req("Fluent German")]
    once = triage.guard(reqs)
    assert triage.guard(once) == once
    assert reqs[0] == req("6+ years experience")


def test_guard_restarts_from_the_model_label():
    # A row saved under older rules is re-judged from the model's own label, not from the old result.
    stale = {"text": "Right to work in the UK", "kind": "soft", "status": "HARD-MISSING",
             "model_kind": "hard", "guard": "soft: old rule"}
    assert triage.guard([stale]) == [req("Right to work in the UK")]


def test_evaluate_counts_false_positives():
    labels = {"a": "no", "b": "no", "c": "apply"}
    r = triage.evaluate(labels, {"a": {"verdict": "maybe"}, "b": {"verdict": "no"}, "c": {"verdict": "apply"}})
    assert (r["false_positives"], r["fitting_blocked"], r["agree"]) == (1, 0, 2)


def write_s2(path, rows):
    (path / "s2.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


ROWS = [
    {"id": "asana", "requirements": [req("6+ years experience")], "verdict": "no"},
    {"id": "k8s", "requirements": [req("5 years of production Kubernetes experience")], "verdict": "no"},
    {"id": "de", "requirements": [req("Fluent German")], "verdict": "no"},
    {"id": "ok", "requirements": [req("Sales", status="PROVEN")], "verdict": "apply"},
]
LABELS = {"asana": "maybe", "k8s": "no", "de": "no", "ok": "apply"}


def test_rescore_preview_is_read_only(tmp_path):
    # Review item 2: the default run reports but writes nothing, so the stored verdicts survive.
    write_s2(tmp_path, ROWS)
    original = (tmp_path / "s2.jsonl").read_bytes()
    out = s2run.rescore(tmp_path, LABELS, [])
    assert (tmp_path / "s2.jsonl").read_bytes() == original
    assert sorted(p.name for p in tmp_path.iterdir()) == ["s2.jsonl"]
    assert out["mode"].startswith("preview")
    assert out["verdict_changes"] == {"no -> apply": 1, "no -> maybe": 1}
    assert (out["no_before"], out["no_after"]) == (3, 1)
    assert out["labels_before"]["fitting_blocked"] == 1 and out["labels_after"]["fitting_blocked"] == 0
    assert out["labels_before"]["false_positives"] == 0 and out["labels_after"]["false_positives"] == 1
    assert [c["id"] for c in out["changed_labelled"]] == ["asana", "k8s"]
    assert {(w["id"], w["after"]) for w in out["still_wrong"]} == {("asana", "apply"), ("k8s", "maybe")}


def test_rescore_write_backs_up_and_repeats_identically(tmp_path):
    write_s2(tmp_path, ROWS)
    original = (tmp_path / "s2.jsonl").read_bytes()
    out = s2run.rescore(tmp_path, LABELS, [], write=True, stamp="T1")
    backup = tmp_path / "s2.jsonl.before-rescore-T1"
    assert out["backup"] == str(backup) and backup.read_bytes() == original
    first = (tmp_path / "s2.jsonl").read_bytes()
    saved = {json.loads(line)["id"]: json.loads(line) for line in first.decode().splitlines()}
    assert saved["asana"]["verdict"] == "apply" and saved["asana"]["requirements"][0]["guard"] == "soft: years"
    # Review item 4: a second run changes nothing and writes the same bytes.
    again = s2run.rescore(tmp_path, LABELS, [], write=True, stamp="T2")
    assert again["verdict_changes"] == {} and (tmp_path / "s2.jsonl").read_bytes() == first


def test_rescore_without_file(tmp_path):
    assert s2run.rescore(tmp_path, write=True)["stored"] == 0
    assert list(tmp_path.iterdir()) == []
