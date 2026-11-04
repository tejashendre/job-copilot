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
