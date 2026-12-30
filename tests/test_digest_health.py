"""Run health in the daily digest: a broken source reaches the owner instead of waiting in the report."""

import json
from datetime import datetime, timezone

from jobcopilot import notify

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)


def write(tmp_path, **kw):
    h = {"run_id": "r", "started": "2026-11-20T04:00:00+00:00", "finished": "2026-11-20T05:00:00+00:00",
         "boards_failed": [], "per_ats": {}}
    h.update(kw)
    (tmp_path / "run_health.json").write_text(json.dumps(h), encoding="utf-8")


def test_a_healthy_run_adds_nothing(tmp_path):
    write(tmp_path, per_ats={"greenhouse": {"ok": 900, "failed": 30}, "workday": {"ok": 5, "failed": 9}})
    assert notify.run_health(tmp_path, NOW) == []


def test_failed_feed_failing_ats_and_stale_run_are_named(tmp_path):
    write(tmp_path, finished="2026-11-18T05:00:00+00:00",
          boards_failed=["feed:nav_no: HTTP 401 from https://x", "workday:acme.wd1/Ext: HTTP 429", "feed:nav_no: again"],
          per_ats={"workday": {"ok": 56, "failed": 393}, "feed": {"ok": 7, "failed": 1}})
    (line,) = notify.run_health(tmp_path, NOW)
    assert "last collect finished 2026-11-18, 55 hours ago" in line
    assert "feeds failed: nav_no" in line and "workday: 56 boards read, 393 failed" in line and "feed:" not in line


def test_missing_or_unreadable_record_is_said(tmp_path):
    assert "no data/run_health.json" in notify.run_health(tmp_path, NOW)[0]
    write(tmp_path, finished="", started="garbage")
    assert "no readable finish time" in notify.run_health(tmp_path, NOW)[0]


def test_digest_carries_the_warning(tmp_path):
    (tmp_path / "site_jobs.jsonl").write_text("", encoding="utf-8")
    write(tmp_path, boards_failed=["feed:adzuna: HTTP 500"])
    text = notify.digest(tmp_path, "2026-11-20")
    assert "Run health: " in text and "feeds failed: adzuna" in text


def test_a_held_back_site_file_is_said(tmp_path):
    write(tmp_path)
    (tmp_path / "site_jobs.jsonl.rejected").write_text("{}\n", encoding="utf-8")
    assert "held back as too small" in notify.run_health(tmp_path, NOW)[0]
