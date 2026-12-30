"""Long form answers drafted from the dossier (slice 6.2). Offline: the model is a fake.

The rules under test: no right-to-work question is ever sent or drafted, the owner's own answers win,
a draft about work authorisation or with a number not in the profile is thrown away, and the pack shows
every kept draft as a draft."""

from __future__ import annotations

import json

import pytest

from jobcopilot import config
from jobcopilot.ai import Provider, Router
from jobcopilot.apply import answers
from jobcopilot.apply import pack as ap
from jobcopilot.collect import runner
from jobcopilot.models import Job

PROFILE = "Partner consulting at Northwind: resolved 40 partner cases a week. Built a job search pipeline."
DOSSIER = {"id": "a", "key": "k1", "fit": [{"requirement": "Onboarding", "status": "PROVEN",
                                          "evidence": "Partner consulting", "talking_point": "x"}],
           "pitches": ["p1", "p2", "p3"], "proof_of_work": "A checklist."}
QUESTIONS = [
    {"label": "Are you legally authorized to work in the Netherlands?", "required": True, "kind": "input_text"},
    {"label": "Will you require visa sponsorship?", "required": True, "kind": "input_text"},
    {"label": "What is your notice period?", "required": True, "kind": "input_text"},
    {"label": "Why do you want to join our partner team?", "required": True, "kind": "textarea"},
    {"label": "Describe a time you handled a difficult client.", "required": False, "kind": "textarea"},
    {"label": "Do you have a driving licence?", "required": True, "kind": "boolean"},
    {"label": "Resume", "required": True, "kind": "input_file"},
]
LONG = ["Why do you want to join our partner team?", "Describe a time you handled a difficult client."]


def mk(i="a", score=0.9, **kw):
    d = dict(id=i, ats="greenhouse", board="acme", external_id=i, company="Co", title=f"T{i}", url="u",
             s0_pass=True, s1_score=score, visa="OPEN", description="Onboard partners.")
    d.update(kw)
    return Job(**d)


def router(reply, calls=None, limit=1000):
    def call(client, system, user):
        if calls is not None:
            calls.append((system, user))
        return json.dumps(reply(json.loads(user)) if callable(reply) else reply)
    return Router([Provider("strong", 2, limit, call)], reserve=0)


def echo(text_for):
    return lambda user: {"answers": [{"question": q, "answer": text_for(q)} for q in user["questions"]]}


def test_only_free_text_questions_nothing_else_answers_are_sent():
    assert answers.long_questions(QUESTIONS) == LONG


def test_the_prompt_carries_only_profile_posting_dossier_and_labels():
    calls = []
    kept, refused = answers.draft(router(echo(lambda q: "I resolved 40 partner cases a week."), calls),
                                  PROFILE, mk(), DOSSIER, LONG)
    assert refused == [] and set(kept) == set(LONG)
    system, user = calls[0]
    assert PROFILE in system and "Never mention work authorisation" in system
    sent = json.loads(user)
    assert set(sent) == {"title", "company", "text", "dossier", "questions"}
    assert sent["questions"] == LONG and set(sent["dossier"]) == {"fit", "pitches", "proof_of_work"}


@pytest.mark.parametrize("text, why", [
    ("I am authorized to work in the EU.", "mentions work authorisation"),
    ("I would not need visa sponsorship.", "mentions work authorisation"),
    ("As an EU citizen I can start soon.", "mentions work authorisation"),
    ("I raised revenue by 35% in a year.", "holds the number 35"),
    ("I resolved 400 partner cases a week.", "holds the number 400"),
])
def test_a_draft_that_breaks_a_rule_is_thrown_away(text, why):
    kept, refused = answers.draft(router(echo(lambda q: text)), PROFILE, mk(), DOSSIER, LONG)
    assert kept == {} and len(refused) == 2 and all(why in r for r in refused)


def test_an_unasked_question_or_an_empty_answer_is_not_kept():
    reply = {"answers": [{"question": LONG[0], "answer": ""},
                         {"question": "Are you legally authorized to work here?", "answer": "Yes"},
                         {"question": LONG[1], "answer": "I listened, then fixed the case \u2014 fast."}]}
    kept, _ = answers.draft(router(reply), PROFILE, mk(), DOSSIER, LONG)
    assert kept == {LONG[1]: "I listened, then fixed the case - fast."}   # and the em dash is replaced


def test_no_questions_means_no_call():
    calls = []
    assert answers.draft(router({}, calls), PROFILE, mk(), DOSSIER, []) == ({}, [])
    assert calls == []


def write_jsonl(path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def setup_data(tmp_path):
    runner.save_jobs(tmp_path / "jobs_live.jsonl", [mk("a", 0.9), mk("b", 0.5), mk("c", 0.7), mk("d", 0.8, status="closed")])
    write_jsonl(tmp_path / "dossiers.jsonl", [{**DOSSIER, "id": i} for i in ("a", "b", "d")])
    write_jsonl(tmp_path / "forms.jsonl", [{"id": i, "questions": QUESTIONS} for i in ("a", "b", "c", "d")])


def test_run_drafts_jobs_with_a_dossier_and_a_form_best_first_and_skips_them_next_time(tmp_path):
    setup_data(tmp_path)
    calls = []
    r = router(echo(lambda q: "I built a job search pipeline."), calls)
    out = answers.run(tmp_path, r, PROFILE, limit=1)
    assert out["written"] == 1 and out["candidates"] == 1   # c has no dossier, d is closed
    rows = [json.loads(x) for x in (tmp_path / "answer_drafts.jsonl").read_text().splitlines()]
    assert [row["id"] for row in rows] == ["a"] and set(rows[0]["answers"]) == set(LONG)
    assert "Edit before use" in rows[0]["note"]
    answers.run(tmp_path, r, PROFILE)
    again = answers.run(tmp_path, r, PROFILE)
    assert again["written"] == 0 and len(calls) == 2   # a, then b; nothing on the third run


def test_run_stops_cleanly_when_quotas_are_spent(tmp_path):
    setup_data(tmp_path)
    out = answers.run(tmp_path, Router([Provider("strong", 2, 0, lambda *a: "{}")], reserve=0), PROFILE)
    assert out["written"] == 0 and out["waiting"] == 2
    assert not (tmp_path / "answer_drafts.jsonl").exists()


def test_the_pack_fills_only_unanswered_questions_with_drafts_and_marks_them():
    drafts = {LONG[0]: "I want to grow partner onboarding.",
              "Are you legally authorized to work in the Netherlands?": "Yes",   # must never be used
              "What is your notice period?": "Tomorrow"}                       # the owner's file wins
    rows = ap.answer_questions(QUESTIONS, "NL", "unknown", drafts)
    by = {r["label"]: r for r in rows}
    assert by[LONG[0]] == {"label": LONG[0], "required": True, "answer": "I want to grow partner onboarding.",
                           "source": "draft from dossier"}
    auth = by["Are you legally authorized to work in the Netherlands?"]
    assert auth["source"] == "no answer written" and "Yes" != auth["answer"]
    assert by["What is your notice period?"]["source"] in ("config/answers.yaml", "not filled in")
    assert by[LONG[1]]["source"] == ""


def test_the_pack_text_and_checks_flag_drafts():
    rules = __import__("jobcopilot.shortlist.rules", fromlist=["Rules"])
    r = rules.Rules(config.target_profile(), config.portfolio())
    j = {"id": "a", "title": "Implementation Consultant", "company": "Acme", "country": "DE",
         "description": "customer onboarding", "url": "u"}
    p = ap.build(j, rules.assess(j, r, "unknown"), r, questions=QUESTIONS, drafts={LONG[0]: "I want this."})
    assert any("drafts were written by a model" in c for c in p.checks)
    assert f"{LONG[0]} (required) [draft, edit before use]" in ap.as_text(p)
