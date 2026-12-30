"""Slice 6.1: follow-up reminders from the owner's own "I applied" events, on the /applied page and in the
daily digest. A reminder only: nothing is written or sent to an employer."""

import json
import os
from datetime import date
from pathlib import Path

from jobcopilot import notify
from jobcopilot.apply import followup
from jobcopilot.site import store


def _applied(jid, on, title="Analyst", company="Acme"):
    return {"type": "applied", "job_id": jid, "ts": f"{on}T09:00:00Z", "payload": {"title": title, "company": company}}


TODAY = date(2026, 11, 18)


def test_rows_give_the_next_follow_up_from_the_reach_plan_days():
    events = [_applied("a", "2026-11-16"), _applied("b", "2026-11-13"), _applied("c", "2026-11-06"),
              _applied("d", "2026-10-01")]
    rows = {r["id"]: r for r in followup.rows(events, store.latest_decisions(events), TODAY, {"a": "https://x/a"})}
    assert rows["a"]["next"] == "follow up on day 5 (in 3 days)" and rows["a"]["open"] and rows["a"]["url"] == "https://x/a"
    assert rows["b"]["next"] == "follow up today" and rows["b"]["due_today"]
    assert rows["c"]["next"] == "follow up today" and rows["c"]["days"] == 12
    assert rows["d"]["next"] == "both follow-ups are past: stop" and not rows["d"]["due_today"]
    assert [r["id"] for r in followup.rows(events, store.latest_decisions(events), TODAY)] == ["a", "b", "c", "d"]


def test_a_job_skipped_after_applying_or_a_bad_date_is_not_reminded():
    events = [_applied("a", "2026-11-13"), {"type": "skipped", "job_id": "a", "ts": "2026-11-14T09:00:00Z"},
              _applied("b", "not-a-date")]
    assert followup.rows(events, store.latest_decisions(events), TODAY) == []


def test_digest_lists_follow_ups_due_today(tmp_path, monkeypatch):
    (tmp_path / "site_jobs.jsonl").write_text("", encoding="utf-8")
    events = [_applied("b", "2026-11-13", "Deployment Strategist", "Northwind"), _applied("a", "2026-11-16")]
    Path(os.environ["JOBCOPILOT_EVENTS_PATH"]).write_text("\n".join(json.dumps(e) for e in events), encoding="utf-8")
    monkeypatch.setenv("JOBCOPILOT_SITE_URL", "https://jobs.example")
    text = notify.digest(tmp_path, "2026-11-18")
    assert "Follow-ups due today (1)" in text
    assert "0 of 1 applications today (IST)" in text
    assert "https://jobs.example/shortlist?market=all&focus=ai" in text
    assert "- Deployment Strategist at Northwind (applied 2026-11-13, day 5)" in text
    assert "Acme" not in text and "https://jobs.example/applied" in text


def test_digest_without_follow_ups_due_has_no_follow_up_section(tmp_path):
    (tmp_path / "site_jobs.jsonl").write_text("", encoding="utf-8")
    assert "Follow-ups" not in notify.digest(tmp_path, "2026-11-18")
