"""Offline checks of the Oracle deployment files (slice 5.1): they stay consistent with the code and
never open the site without a login or put secrets in git. The image itself is built and run by hand
(docs/ORACLE_DEPLOY.md, "Verify")."""

from __future__ import annotations

import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "deploy"


def compose() -> dict:
    return yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))


def test_site_is_bound_to_loopback_only():
    ports = compose()["services"]["site"]["ports"]
    assert ports and all(p.startswith("127.0.0.1:") for p in ports)


def test_collector_only_runs_on_demand_and_writes_state_paths_the_site_reads():
    c = compose()
    assert c["services"]["collector"]["profiles"] == ["collect"]
    env = c["x-common"]["environment"]
    assert env["JOBCOPILOT_EVENTS_PATH"].startswith("/state/") and env["JOBCOPILOT_LABELS_PATH"].startswith("/state/")
    vols = c["x-common"]["volumes"]
    assert any(v.endswith(":/app/data") for v in vols) and any(v.endswith(":/app/.cache") for v in vols)


def test_no_secret_values_in_deploy_files():
    files = [ROOT / "compose.yaml", ROOT / "Dockerfile", *DEPLOY.rglob("*")]
    for f in files:
        if f.is_file():
            text = f.read_text(encoding="utf-8")
            assert "PASSWORD=" not in text and "API_KEY=" not in text, f
            assert chr(0x2014) not in text, f


def test_collect_script_merges_registry_state_before_collect():
    s = (DEPLOY / "collect.sh").read_text(encoding="utf-8")
    assert s.index("merge-state") < s.index("jobcopilot collect")
    assert "set -euo pipefail" in s  # a crashed collect must fail the systemd unit


def test_systemd_units_point_at_files_that_exist():
    for unit in (DEPLOY / "oracle" / "systemd").iterdir():
        text = unit.read_text(encoding="utf-8")
        for token in text.split():
            if "@REPO@/" in token:
                assert (ROOT / token.split("@REPO@/", 1)[1]).exists(), (unit.name, token)
    timer = (DEPLOY / "oracle" / "systemd" / "jobcopilot-collect.timer").read_text(encoding="utf-8")
    assert "OnCalendar=" in timer and "Persistent=true" in timer


def test_shell_scripts_parse():
    import sys, shutil, pytest
    if sys.platform == "win32" or not shutil.which("bash"):
        pytest.skip("bash syntax check requires a Unix environment")
    for script in [DEPLOY / "collect.sh", *(DEPLOY / "oracle").glob("*.sh")]:
        subprocess.run(["bash", "-n", str(script)], check=True)


def test_image_keeps_editable_install_so_config_paths_resolve_to_app():
    d = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert 'pip install -e ".[enrich,match,site]"' in d and "WORKDIR /app" in d
    assert "COPY data/companies.csv ./seed/companies.csv" in d


def test_labels_are_seeded_by_install_before_the_site_can_write_one():
    install = (DEPLOY / "oracle" / "install.sh").read_text(encoding="utf-8")
    assert install.index("state/eval_labels.csv") < install.index("systemctl enable")
    assert "eval_labels" not in (DEPLOY / "collect.sh").read_text(encoding="utf-8")


def test_shares_the_vps_politely_with_the_trading_agent():
    c = compose()
    assert set(c["services"]) == {"site", "collector"}            # no second proxy fighting Nginx for 80/443
    assert c["services"]["collector"]["cpu_shares"] < 1024
    assert all("3000" not in p for p in c["services"]["site"]["ports"])   # the trading dashboard's port
    nginx = (DEPLOY / "oracle" / "nginx-jobcopilot.conf").read_text(encoding="utf-8")
    assert "proxy_pass http://127.0.0.1:8000;" in nginx


def test_deploy_workflow_is_manual_only_and_never_prints_or_overwrites_the_password():
    wf_path = ROOT / ".github" / "workflows" / "deploy-oracle.yml"
    wf = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
    assert list(wf[True]) == ["workflow_dispatch"]                 # yaml reads the key `on` as True
    script = wf["jobs"]["deploy"]["steps"][0]["with"]["script"]
    assert "grep -qx 'JOBCOPILOT_SITE_PASSWORD='" in script           # only fills an empty password
    assert "echo \"$SITE_PASSWORD" not in script and "echo $SITE_PASSWORD" not in script
    assert "git remote set-url origin https://github.com/" in script   # token not left in the clone
    assert chr(0x2014) not in wf_path.read_text(encoding="utf-8")


# --- sync-oracle: labels, decisions and data from the VPS to GitHub ---

import importlib.util
import json
from datetime import datetime, timezone


def _sync_tools():
    spec = importlib.util.spec_from_file_location("sync_tools", DEPLOY / "oracle" / "sync_tools.py")
    mod = importlib.util.module_from_spec(spec)
    import sys
    before, sys.dont_write_bytecode = sys.dont_write_bytecode, True   # no __pycache__ among the deploy files
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = before
    return mod


def _health(path: Path, finished: str | None) -> Path:
    path.write_text(json.dumps({"run_id": "x", "finished": finished} if finished is not None else {}), encoding="utf-8")
    return path


def test_sync_publishes_vps_data_only_when_its_run_is_newer(tmp_path):
    t = _sync_tools()
    old = _health(tmp_path / "old.json", "2026-11-11T14:06:43+00:00")
    new = _health(tmp_path / "new.json", "2026-11-12T07:30:00+00:00")
    empty = _health(tmp_path / "empty.json", None)
    assert t.newer(new, old) and not t.newer(old, new) and not t.newer(old, old)
    assert t.newer(old, empty)                           # first publish: the branch has no run yet
    assert not t.newer(empty, old)                       # a VPS run that never finished is not published
    assert not t.newer(tmp_path / "missing.json", old)
    (tmp_path / "torn.json").write_text("{", encoding="utf-8")
    assert not t.newer(tmp_path / "torn.json", old)


def test_sync_age_decides_the_fallback_collect(tmp_path):
    t = _sync_tools()
    now = datetime(2026, 11, 12, 15, 47, tzinfo=timezone.utc)
    assert t.age_hours(_health(tmp_path / "a.json", "2026-11-12T07:30:00+00:00"), now) == 8
    assert t.age_hours(_health(tmp_path / "b.json", "2026-11-11T05:40:00Z"), now) == 34
    assert t.age_hours(_health(tmp_path / "c.json", None), now) == t.UNKNOWN_AGE    # unknown counts as stale
    assert t.age_hours(tmp_path / "missing.json", now) == t.UNKNOWN_AGE


def test_sync_label_count_matches_the_site_reader(tmp_path):
    from jobcopilot.site import store
    t = _sync_tools()
    f = tmp_path / "eval_labels.csv"
    f.write_text("job_url,label,reason,title,company,job_id,labelled_at,tags\n"
                 "u1,no,r,T1,C,a1,2026-10-14T11:48:09Z,\n"
                 "u1,apply,r,T1,C,a1,2026-10-14T11:48:16Z,\n"     # a later row replaces the earlier one
                 "u2,maybe,r,T2,C,b2,2026-10-14T11:49:00Z,language\n"
                 "u3,no,r,T3,C,,2026-10-14T11:50:00Z,\n", encoding="utf-8")   # no job_id: skipped
    assert t.count_labels(f) == "2 jobs labelled (apply 1, maybe 1, no 0), 4 rows"
    assert len(store.read_labels(f)) == 2


def test_sync_workflow_never_runs_on_pull_requests_and_takes_only_the_listed_files():
    text = (ROOT / ".github" / "workflows" / "sync-oracle.yml").read_text(encoding="utf-8")
    wf = yaml.safe_load(text)
    assert set(wf[True]) == {"schedule", "workflow_dispatch"}      # yaml reads the key `on` as True
    assert "pull_request" not in text
    assert ".env" not in text                                      # the secrets file never leaves the VPS
    assert "refs/heads/main" not in text                           # only the state and data branches are pushed
    assert "refs/heads/state" in text and "refs/heads/data" in text
    assert "rm -f ~/.ssh/id_vps" in text


def test_status_script_is_read_only_and_prints_key_names_not_values():
    text = (DEPLOY / "oracle" / "status.sh").read_text(encoding="utf-8")
    for word in ("systemctl restart", "systemctl start", "systemctl stop", "docker compose up", "rm -", " > /", "tee "):
        assert word not in text, word
    assert "cut -d= -f1" in text       # .env: the part before "=" only


def test_eval_triage_reads_the_labels_file_the_site_writes():
    text = (ROOT / "jobcopilot" / "cli.py").read_text(encoding="utf-8")
    assert 'triage.read_labels(config.CONFIG_DIR / "eval_labels.csv")' not in text
    assert "JOBCOPILOT_LABELS_PATH" in text
