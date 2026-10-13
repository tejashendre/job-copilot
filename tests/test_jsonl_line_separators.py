"""Job and event files are JSON Lines. Descriptions can hold U+2028 / U+2029 / U+0085, which
str.splitlines() treats as line breaks; every reader must split on "\n" only."""

import json

from jobcopilot.collect import runner
from jobcopilot.logger import views
from jobcopilot.models import Job
from jobcopilot.site import store

ODD = "Line one line two para\u0085next"


def test_site_reads_jobs_with_unicode_line_separators(tmp_path):
    job = Job(id="a1", ats="greenhouse", board="x", external_id="1", company="X", title="T",
              url="https://x/1", description=ODD)
    runner.save_jobs(tmp_path / "jobs_live.jsonl", [job])
    assert store.load_jobs(tmp_path)[0].description == ODD


def test_event_readers_survive_unicode_line_separators(tmp_path, monkeypatch):
    path = tmp_path / "events.jsonl"
    path.write_text(json.dumps({"ts": "2026-10-13T00:00:00Z", "type": "skipped", "job_id": "a1",
                                "payload": {"reason": ODD}}, ensure_ascii=False) + "\n", encoding="utf-8")
    assert store.read_events(path)[0]["payload"]["reason"] == ODD
    assert views.load_events(path)[0].payload["reason"] == ODD
