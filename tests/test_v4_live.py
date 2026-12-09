"""Running live: the sync guards, the watchdog, and the shortlist page tools (search, order, pages, navigation)."""

import importlib.util
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from jobcopilot.models import Job  # noqa: E402
from jobcopilot.site.app import create_app  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
# Loaded from its file, as the workflow runs it, and without leaving a bytecode cache in deploy/.
_spec = importlib.util.spec_from_file_location("sync_tools", ROOT / "deploy" / "oracle" / "sync_tools.py")
sync_tools = importlib.util.module_from_spec(_spec)
_keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True
_spec.loader.exec_module(sync_tools)
sys.dont_write_bytecode = _keep

AUTH = ("tej", "pw")
DUTIES = ("You will run customer discovery with stakeholders, scope AI prototypes and demos, integrate them "
          "with APIs, drive adoption and measure the business value (ROI).")


# Sync: labels and decisions are append-only, and the costly fallback is rate-limited.

def test_a_shorter_state_file_from_the_vps_never_replaces_the_branch_copy(tmp_path):
    old, new = tmp_path / "old.csv", tmp_path / "new.csv"
    old.write_text("h\na\nb\n", encoding="utf-8")
    new.write_text("h\na\n", encoding="utf-8")
    assert not sync_tools.not_shorter(new, old)            # the VPS lost a row: keep the branch copy
    new.write_text("h\na\nb\n\nc\n", encoding="utf-8")
    assert sync_tools.not_shorter(new, old)
    assert sync_tools.not_shorter(new, tmp_path / "missing.csv")
    assert not sync_tools.not_shorter(tmp_path / "missing.csv", old)
    assert sync_tools.main(["not-shorter", str(new), str(old)]) == 0


def test_hours_since_reads_a_timestamp_and_treats_none_as_never():
    now = datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc)
    assert sync_tools.hours_since("2026-11-15T06:00:00Z", now) == 6
    assert sync_tools.hours_since("", now) == sync_tools.UNKNOWN_AGE
    assert sync_tools.hours_since("not a date", now) == sync_tools.UNKNOWN_AGE


def test_sync_workflow_keeps_the_github_collect_as_a_rate_limited_last_resort():
    text = (ROOT / ".github/workflows/sync-oracle.yml").read_text(encoding="utf-8")
    wf = yaml.safe_load(text)
    assert int(wf["env"]["STALE_HOURS"]) >= 48                      # the VPS watchdog acts at 30 hours, first
    assert "hours-since" in text and "not started again" in text    # never a second 105-minute run in the window
    assert "not-shorter" in text and "data/watchlist.json" in text
    crons = [s["cron"] for s in wf[True]["schedule"]]
    # at most six runs a day of about two minutes: some 370 of the 2,000 free Actions minutes a month
    assert len(crons) == 1 and len(crons[0].split()[1].split(",")) <= 6


def test_tests_workflow_cancels_superseded_runs():
    wf = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    assert wf["concurrency"]["cancel-in-progress"] is True


def test_watchdog_is_installed_and_only_restarts_and_notifies():
    watch = (ROOT / "deploy/oracle/watch.sh").read_text(encoding="utf-8")
    assert "force-recreate site" in watch and "systemctl start --no-block jobcopilot-collect.service" in watch
    assert "-mmin -720" in watch                                    # a stale collect is restarted at most twice a day
    for forbidden in ("rm -rf", "git ", "> \"$JC_HOME/data", "> \"$JC_HOME/state"):
        assert forbidden not in watch
    assert "jobcopilot-watch.timer" in (ROOT / "deploy/oracle/install.sh").read_text(encoding="utf-8")
    timer = (ROOT / "deploy/oracle/systemd/jobcopilot-watch.timer").read_text(encoding="utf-8")
    assert "OnUnitActiveSec=15min" in timer
    assert "watchlist.json" in (ROOT / "deploy/oracle/backup.sh").read_text(encoding="utf-8")


def test_deploy_reuses_the_hostname_of_an_earlier_deploy():
    assert "/hostname" in (ROOT / "deploy/oracle/nginx.sh").read_text(encoding="utf-8")
    deploy = (ROOT / ".github/workflows/deploy-oracle.yml").read_text(encoding="utf-8")
    assert "/srv/jobcopilot/hostname" in deploy and "tr -cd 'A-Za-z0-9.-'" in deploy


# The shortlist page.

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBCOPILOT_SITE_USER", "tej")
    monkeypatch.setenv("JOBCOPILOT_SITE_PASSWORD", "pw")
    monkeypatch.setenv("JOBCOPILOT_EVENTS_PATH", str(tmp_path / "events.jsonl"))
    monkeypatch.setenv("JOBCOPILOT_LABELS_PATH", str(tmp_path / "labels.csv"))
    jobs = [Job(id=f"j{i:03}", ats="greenhouse", board=f"b{i}", external_id=str(i), company=f"Employer {i:03}",
                title="Implementation Consultant" if i % 2 else "Onboarding Specialist", url=f"https://x/{i}",
                visa="OPEN", s0_pass=True, country="DE" if i % 3 else "FR", location_raw="Berlin", description=DUTIES,
                first_seen=f"2026-10-{1 + i % 28:02}T00:00:00Z") for i in range(95)]
    (tmp_path / "jobs_live.jsonl").write_text("\n".join(json.dumps(j.to_dict()) for j in jobs), encoding="utf-8")
    return TestClient(create_app(tmp_path))


def test_the_list_is_paged_and_every_job_is_on_exactly_one_page(client):
    seen = []
    for page in (1, 2, 3):
        html = client.get(f"/shortlist?page={page}", auth=AUTH).text
        assert f"page {page} of 3" in html
        seen += [part.split('"')[0] for part in html.split('id="job-')[1:]]
    assert len(seen) == len(set(seen)) == 95
    assert "page 3 of 3" in client.get("/shortlist?page=99", auth=AUTH).text     # out of range: the last page


def test_search_filters_by_title_or_employer_and_keeps_the_counts_in_step(client):
    html = client.get("/shortlist?q=onboarding", auth=AUTH).text
    assert "Onboarding Specialist" in html and "Implementation Consultant" not in html
    assert "48 roles in this list" in html
    one = client.get("/shortlist?q=employer+007", auth=AUTH).text
    assert "1 role in this list" in one and "Employer 007" in one
    assert "No job qualifies" in client.get("/shortlist?q=zzzz", auth=AUTH).text


def test_newest_first_order_and_country_filter(client):
    html = client.get("/shortlist?sort=new", auth=AUTH).text
    dates = [part[:10] for part in html.split("first seen ")[1:]]
    assert dates == sorted(dates, reverse=True) and dates[0] == "2026-10-28"
    fr = client.get("/shortlist?country=FR", auth=AUTH).text
    assert "32 roles in this list" in fr


def test_a_decision_returns_to_the_same_page_and_filters(client):
    html = client.get("/shortlist?q=onboarding&page=2", auth=AUTH).text
    assert 'name="back" value="/shortlist?q=onboarding&amp;page=2"' in html


def test_every_page_carries_the_same_navigation(client):
    for path in ("/shortlist", "/market", "/applied", "/", "/label"):
        html = client.get(path, auth=AUTH).text
        for target in ('href="/shortlist"', 'href="/market"', 'href="/applied"', 'href="/label"', 'action="/logout"'):
            assert target in html, (path, target)
    assert 'href="/shortlist" class="here"' in client.get("/shortlist", auth=AUTH).text
    assert 'href="/market" class="here"' in client.get("/market", auth=AUTH).text


def test_collect_workflow_guards_disk_space_and_runs_current_actions():
    # Runs 42369459863 and 42824949182 died after about 105 minutes with "No space left on device".
    text = (ROOT / ".github/workflows/collect.yml").read_text(encoding="utf-8")
    wf = yaml.safe_load(text)
    names = [s.get("name", "") for s in wf["jobs"]["collect"]["steps"]]
    assert names.index("Free disk space") < names.index("Check free disk space") < names.index("Collect")
    assert "fallocate" not in text and "swapoff" not in text        # no swap file on the disk the save needs
    assert "/opt/hostedtoolcache/CodeQL" in text and "/opt/hostedtoolcache/Python" not in text
    assert "rm -f .cache/jobs_live.jsonl.gz" in text
    assert wf["jobs"]["collect"]["timeout-minutes"] >= 150          # a run takes about 105 minutes
    for f in (ROOT / ".github/workflows").glob("*.yml"):            # Node 20 actions are deprecated on the runners
        body = f.read_text(encoding="utf-8")
        for old in ("actions/checkout@v4", "actions/setup-python@v5", "@v4\n"):
            assert old not in body, (f.name, old)
    watch = (ROOT / "deploy/oracle/watch.sh").read_text(encoding="utf-8")
    assert "disk_low" in watch and "-mmin -1440" in watch


def _health(tmp_path, name, finished):
    p = tmp_path / name
    p.write_text(json.dumps({"finished": finished}), encoding="utf-8")
    return p


def test_sync_never_publishes_a_run_that_is_still_being_written(tmp_path):
    vps = _health(tmp_path, "vps.json", "2026-11-20T21:18:16+00:00")      # fetch ended, collect still running
    branch = _health(tmp_path, "branch.json", "2026-11-20T05:40:00+00:00")
    report, empty = tmp_path / "report.txt", tmp_path / "empty.txt"
    report.write_text("boards: 4017 ok\n", encoding="utf-8")
    empty.write_text("", encoding="utf-8")
    running, done = tmp_path / "running.txt", tmp_path / "done.txt"
    running.write_text("== units\njobcopilot-collect.service: activating, static\n", encoding="utf-8")
    done.write_text("== units\njobcopilot-collect.service: inactive, static\n", encoding="utf-8")
    assert sync_tools.publish_decision(running, vps, branch, report, report)[0] is False
    assert sync_tools.publish_decision(done, vps, branch, empty, report)[0] is False     # no report yet
    assert sync_tools.publish_decision(done, vps, branch, report, report) == (True, "a newer run")


def test_sync_replaces_a_branch_copy_published_before_its_run_finished(tmp_path):
    vps = _health(tmp_path, "vps.json", "2026-11-20T21:18:16+00:00")
    same = _health(tmp_path, "branch.json", "2026-11-20T21:18:16+00:00")
    report, empty = tmp_path / "report.txt", tmp_path / "empty.txt"
    report.write_text("boards: 4017 ok\n", encoding="utf-8")
    empty.write_text("", encoding="utf-8")
    done = tmp_path / "done.txt"
    done.write_text("jobcopilot-collect.service: inactive, static\n", encoding="utf-8")
    ok, why = sync_tools.publish_decision(done, vps, same, report, empty)
    assert ok and "published before it finished" in why
    assert sync_tools.publish_decision(done, vps, same, report, report)[0] is False      # already complete
    text = (ROOT / ".github/workflows/sync-oracle.yml").read_text(encoding="utf-8")
    assert "sync_tools.py publish /tmp/vps/vps_status.txt" in text
