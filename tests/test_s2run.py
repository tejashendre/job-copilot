"""S2 run over a data folder (slice 3.2/3.3). Offline."""

import json

import httpx
import respx

from jobcopilot.ai import Provider, Router
from jobcopilot.ai.router import BATCH_REPLY
from jobcopilot.match import forms, s2run
from jobcopilot.models import Job

QS = {"questions": [{"label": "Are you authorized to work in the EU?", "required": True, "fields": [{"type": "input_text"}]}]}


def mk(i, score, **kw):
    d = dict(id=i, ats="greenhouse", board="acme", external_id=i, company="Co", title=f"T{i}", url="u",
             s0_pass=True, s1_score=score, visa="OPEN", description="d")
    d.update(kw)
    return Job(**d)


def router():
    def call(client, system, user):
        return json.dumps({"items": [{"id": it["id"], "requirements": [{"text": "x", "kind": "hard", "status": "PROVEN"}]}
                                     for it in json.loads(user.removesuffix(BATCH_REPLY))]})
    return Router([Provider("fake", 1, 1000, call)])


@respx.mock
def test_run_triages_top_jobs_and_reads_forms(tmp_path):
    jobs = [mk("a", 0.9), mk("b", 0.8), mk("c", 0.7), mk("d", 0.99, visa="CLOSED"), mk("e", 0.95, s0_pass=False)]
    (tmp_path / "jobs_live.jsonl").write_text("".join(json.dumps(j.to_dict()) + "\n" for j in jobs), encoding="utf-8")
    for i in "ab":
        respx.get(forms.GREENHOUSE_URL.format(board="acme", external_id=i)).mock(return_value=httpx.Response(200, json=QS))
    with httpx.Client() as c:
        out = s2run.run(tmp_path, router(), "profile", limit=2, client=c)
    assert out == {"candidates": 2, "triaged": 2, "waiting": 0, "forms_read": 2, "knockouts": 2}
    rows = [json.loads(x) for x in (tmp_path / "s2.jsonl").read_text().splitlines()]
    assert [r["id"] for r in rows] == ["a", "b"] and rows[0]["verdict"] == "apply"
    with httpx.Client() as c:  # second run reads no form again and triages from the cache
        again = s2run.run(tmp_path, router(), "profile", limit=2, client=c)
    assert again["forms_read"] == 0


def test_run_without_jobs_file(tmp_path):
    assert s2run.run(tmp_path, router(), "p")["candidates"] == 0
