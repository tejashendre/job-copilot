"""S3 dossier (slice 3.3), Recruitee form pre-read and knockouts reaching the verdict. Offline: the model is a fake."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
import respx

from jobcopilot import pipeline
from jobcopilot.ai import AllQuotasSpent, Provider, Router
from jobcopilot.collect import runner
from jobcopilot.dossier import build
from jobcopilot.match import forms, s2run
from jobcopilot.match.learn import Learned
from jobcopilot.models import Company, Job
from jobcopilot.registry.store import write_companies

FIXTURE = Path(__file__).parent / "fixtures" / "ats" / "recruitee_bunq.json"
REQS = [{"text": "Customer onboarding", "kind": "hard", "status": "PROVEN"},
        {"text": "SQL", "kind": "soft", "status": "BRIDGEABLE"}]
GOOD = {
    "fit": [{"requirement": "Customer onboarding", "status": "PROVEN", "evidence": "Partner consulting at Northwind",
             "talking_point": "I resolved 40+ partner cases."},
            {"requirement": "SQL", "status": "BRIDGEABLE", "evidence": "30 days: basics; 60: reports; 90: own dashboards",
             "talking_point": "I learn tools fast."}],
    "pitches": ["You are hiring because A. In 90 days I would B, the way I C.",
                "You are hiring because D. In 90 days I would E, the way I F.",
                "You are hiring because G. In 90 days I would H, the way I I."],
    "question": "How do you onboard partners today?",
    "reach": [{"who": "Hiring manager for onboarding", "where": "Company team page", "angle": "The backlog in the posting"}],
    "proof_of_work": "A one-page onboarding checklist.",
}


def mk(i, score=0.9, **kw):
    d = dict(id=i, ats="greenhouse", board="acme", external_id=i, company="Co", title=f"T{i}", url="u",
             s0_pass=True, s1_score=score, visa="OPEN", visa_reason="route exists", description="Onboard partners.")
    d.update(kw)
    return Job(**d)


def router(reply, calls=None, limit=1000):
    def call(client, system, user):
        if calls is not None:
            calls.append((system, user))
        return json.dumps(reply(json.loads(user)) if callable(reply) else reply)
    return Router([Provider("strong", 2, limit, call)], reserve=0)


# ---------------------------------------------------------------- dossier

def test_build_sends_only_profile_and_posting_and_adds_the_fixed_follow_ups():
    calls = []
    d, reason = build.build(router(GOOD, calls), "PROFILE TEXT", mk("a"), REQS)
    assert reason == "" and d["pitches"] == GOOD["pitches"] and d["follow_up_days"] == [5, 12]
    assert "hypothesis" in d["note"]
    system, user = calls[0]
    assert "PROFILE TEXT" in system and "Never mention work authorisation" in system
    assert set(json.loads(user)) == {"title", "company", "text", "requirements"}
    build.build(router(GOOD, calls), "PROFILE TEXT", mk("a"), REQS)
    assert len(calls) == 2   # a new router has no cache; the same router would not call again


@pytest.mark.parametrize("change, why", [
    ({"pitches": GOOD["pitches"][:2]}, "needs exactly 3 pitches"),
    ({"question": " "}, "question or reach plan missing"),
    ({"reach": []}, "question or reach plan missing"),
    ({"question": "Do you offer visa sponsorship?"}, "mentions work authorisation"),
    ({"pitches": [*GOOD["pitches"][:2], "I am authorized to work in the EU."]}, "mentions work authorisation"),
    ({"proof_of_work": "A note that I am an EU citizen."}, "mentions work authorisation"),
])
def test_a_draft_that_breaks_a_rule_is_refused(change, why):
    """Above all: no generated text may speak about work-authorisation status (owner's rule)."""
    d, reason = build.build(router({**GOOD, **change}), "p", mk("a"), REQS)
    assert d is None and reason.startswith(why)


def test_run_takes_the_best_jobs_s2_did_not_rule_out_and_waits_when_quotas_are_spent(tmp_path):
    jobs = [mk("a", 0.9), mk("b", 0.8), mk("c", 0.7), mk("no", 0.99), mk("closed", 0.95, visa="CLOSED"),
            mk("untriaged", 0.97)]
    (tmp_path / "jobs_live.jsonl").write_text("".join(json.dumps(j.to_dict()) + "\n" for j in jobs), encoding="utf-8")
    s2 = [{"id": i, "requirements": REQS, "verdict": v}
          for i, v in (("a", "apply"), ("b", "maybe"), ("c", "apply"), ("no", "no"), ("closed", "apply"))]
    (tmp_path / "s2.jsonl").write_text("".join(json.dumps(r) + "\n" for r in s2), encoding="utf-8")
    calls = []
    out = build.run(tmp_path, router(GOOD, calls), "profile", limit=2)
    assert out == {"candidates": 2, "written": 2, "waiting": 0, "refused": [], "total": 2}
    rows = {r["id"]: r for r in map(json.loads, (tmp_path / "dossiers.jsonl").read_text().splitlines())}
    assert set(rows) == {"a", "b"} and rows["a"]["title"] == "Ta" and len(rows["a"]["pitches"]) == 3
    out = build.run(tmp_path, router(GOOD, calls), "profile", limit=5)   # a and b are done: only c is left
    assert (out["candidates"], out["written"], out["total"]) == (1, 1, 3) and len(calls) == 3
    spent = Router([Provider("strong", 2, 0, lambda *a: "{}")])
    with pytest.raises(AllQuotasSpent):
        build.build(spent, "other profile", jobs[0], REQS)
    out = build.run(tmp_path, spent, "other profile", limit=5)           # a changed profile asks again, and waits
    assert (out["candidates"], out["written"], out["waiting"], out["total"]) == (3, 0, 3, 3)


def test_run_without_files(tmp_path):
    assert build.run(tmp_path, router(GOOD), "p")["candidates"] == 0


# ---------------------------------------------------------------- Recruitee form pre-read (real saved response)

def test_recruitee_questions_from_the_real_fixture():
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    by_offer = forms.parse_recruitee(payload)
    assert len(by_offer) == 2 and sum(len(q) for q in by_offer.values()) == 36
    first = by_offer[str(payload["offers"][0]["id"])]
    assert first[0] == {"label": "What is your github handle", "required": True, "kind": "string"}
    info = [q for q in first if q["kind"] == "infobox"]
    assert info and "<p>" not in info[0]["label"]            # HTML stripped
    # bunq's form states "We are not able to sponsor visas or work permits": a statement, shown like a knockout
    assert any("not able to sponsor visas" in k for k in forms.knockouts(first))
    j = forms.apply_knockout(mk("r", ats="recruitee"), first)
    assert j.visa == "CHECK" and j.knockout_question


@respx.mock
def test_read_form_reads_a_recruitee_board_once_and_ignores_unverified_ats():
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    route = respx.get(forms.RECRUITEE_URL.format(board="bunq")).mock(return_value=httpx.Response(200, json=payload))
    ids = [str(o["id"]) for o in payload["offers"]]
    boards: dict = {}
    with httpx.Client() as c:
        got = [forms.read_form(mk(i, ats="recruitee", board="bunq", external_id=i), c, boards) for i in ids]
        assert forms.read_form(mk("x", ats="recruitee", board="bunq", external_id="0"), c, boards) is None
        assert forms.read_form(mk("y", ats="lever"), c, boards) is None
        respx.get(forms.RECRUITEE_URL.format(board="down")).mock(return_value=httpx.Response(500))
        assert forms.read_form(mk("z", ats="recruitee", board="down"), c, boards) is None
    assert all(got) and route.call_count == 1


# ---------------------------------------------------------------- knockouts reach the verdict

QS = [{"label": "Are you legally authorized to work in the Netherlands?", "required": True, "kind": "select"}]


def test_s2_run_caps_the_published_file_at_once(tmp_path):
    jobs = [mk("a", 0.9), mk("b", 0.8, ats="lever")]
    for name in ("jobs_live.jsonl", "site_jobs.jsonl"):
        (tmp_path / name).write_text("".join(json.dumps(j.to_dict()) + "\n" for j in jobs), encoding="utf-8")
    with respx.mock:
        respx.get(forms.GREENHOUSE_URL.format(board="acme", external_id="a")).mock(return_value=httpx.Response(200, json={
            "questions": [{"label": QS[0]["label"], "required": True, "fields": [{"type": "select"}]}]}))
        with httpx.Client() as c:
            out = s2run.run(tmp_path, Router([]), "profile", client=c)
    assert (out["forms_read"], out["knockouts"]) == (1, 1)
    site = {j.id: j for j in runner.load_jobs(tmp_path / "site_jobs.jsonl")}
    assert site["a"].visa == "CHECK" and "authorized" in site["a"].knockout_question and site["b"].visa == "OPEN"
    assert forms.load_rows(tmp_path / "forms.jsonl") == {"a": QS} and forms.load_rows(tmp_path / "none") == {}


def test_collect_applies_the_forms_file_to_the_fresh_verdict(tmp_path, monkeypatch):
    monkeypatch.setattr("jobcopilot.collect.feeds.FEEDS", {})
    monkeypatch.setattr("jobcopilot.collect.feeds.KEYED_FEEDS", {})
    write_companies(tmp_path / "companies.csv", [Company(slug="greenhouse:acme", name="Acme", ats="greenhouse",
                                                         board="acme", tier=1)])
    jobs = [Job(id=i, ats="greenhouse", board="acme", external_id=i, company="Acme", title=f"Planner {i}", url="u",
                location_raw="Amsterdam, Netherlands", posted_at="2026-11-10") for i in ("a", "b")]
    (tmp_path / "forms.jsonl").write_text(json.dumps({"id": "a", "questions": QS, "knockout": [QS[0]["label"]]}) + "\n")

    class OpenVisa:   # every job OPEN, so the cap is what the test sees
        posting_signals = staticmethod(lambda job: [])
        signals_id = staticmethod(lambda: "t")

        def apply(self, job, company, found):
            job.visa, job.visa_reason = "OPEN", "route exists"

    rep = pipeline.collect(tmp_path, now=datetime(2026, 11, 12, 6, tzinfo=timezone.utc), sleep=lambda s: None,
                           fetch=lambda ats, board, client: [Job.from_dict(j.to_dict()) for j in jobs],
                           rates={"EUR": 1.0}, skills=None, client=httpx.Client(), use_embeddings=False,
                           visa=OpenVisa(), profile="# P\n\n## Proven\n\n- Planning.\n", learned=Learned([]))
    by = {j.id: j for j in runner.load_jobs(tmp_path / "jobs_live.jsonl")}
    assert (by["a"].visa, by["b"].visa) == ("CHECK", "OPEN") and "form asks" in by["a"].visa_reason
    assert rep.knockouts == 1 and rep.visa == {"CHECK": 1, "OPEN": 1}
    assert "1 with a knockout question on the form" in "\n".join(rep.lines())
