import json

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from jobcopilot.models import Job  # noqa: E402
from jobcopilot.site import store  # noqa: E402
from jobcopilot.site.app import create_app  # noqa: E402

AUTH = ("tej", "pw")


def job(i, visa, score, first_seen="2026-10-10T00:00:00Z", **kw):
    return Job(id=i, ats="greenhouse", board="b", external_id=i, company="Acme", title=f"Role {i}",
               url=f"https://x/{i}", visa=visa, s1_score=score, s0_pass=True, first_seen=first_seen, **kw)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBCOPILOT_SITE_USER", "tej")
    monkeypatch.setenv("JOBCOPILOT_SITE_PASSWORD", "pw")
    events = tmp_path / "events.jsonl"
    monkeypatch.setenv("JOBCOPILOT_EVENTS_PATH", str(events))
    jobs = [job("a", "CHECK", 0.9), job("b", "OPEN", 0.5), job("c", "OPEN", 0.7),
            job("d", "CLOSED", 0.99), job("e", "OPEN", 0.8, status="closed"),
            Job(id="f", ats="x", board="b", external_id="f", company="Z", title="Dropped", url="https://x/f",
                visa="OPEN", s1_score=1.0, s0_pass=False)]
    (tmp_path / "jobs_live.jsonl").write_text("\n".join(json.dumps(j.to_dict()) for j in jobs), encoding="utf-8")
    c = TestClient(create_app(tmp_path))
    c.events = events
    return c


def test_requires_auth(client):
    assert client.get("/").status_code == 401
    assert client.get("/", auth=("tej", "wrong")).status_code == 401


def test_locked_when_password_unset(client, monkeypatch):
    monkeypatch.setenv("JOBCOPILOT_SITE_PASSWORD", "")
    assert client.get("/", auth=("tej", "")).status_code == 401


def test_order_open_first_then_score_and_filters(client):
    body = client.get("/", auth=AUTH).text
    assert body.index("Role c") < body.index("Role b") < body.index("Role a")
    for hidden in ("Role d", "Role e", "Dropped"):
        assert hidden not in body


def test_new_since_last_visit(client):
    client.get("/", auth=AUTH)  # first visit logs a `shown` marker
    assert "Nothing new" in client.get("/", auth=AUTH).text
    assert "Role a" in client.get("/?all=1", auth=AUTH).text


def test_actions_append_events_and_hide_job(client):
    assert client.post("/jobs/a/save", auth=AUTH, follow_redirects=False).status_code == 303
    assert client.post("/jobs/b/apply", auth=AUTH).status_code == 200
    assert client.post("/jobs/c/skip", auth=AUTH, content="reason=wrong+country",
                       headers={"content-type": "application/x-www-form-urlencoded"}).status_code == 200
    events = store.read_events(client.events)
    assert [(e["type"], e["job_id"]) for e in events] == [("saved", "a"), ("applied", "b"), ("skipped", "c")]
    assert events[2]["payload"] == {"reason": "wrong country"}
    assert "Nothing new" in client.get("/?all=1", auth=AUTH).text


def test_skip_needs_reason_and_unknown_job_404(client):
    assert client.post("/jobs/a/skip", auth=AUTH).status_code == 422
    assert client.post("/jobs/zzz/save", auth=AUTH).status_code == 404
    assert client.post("/jobs/a/delete", auth=AUTH).status_code == 404
    assert not client.events.exists()
