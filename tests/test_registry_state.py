"""The collect run must keep main's registry and take only run state from the data branch."""

from pathlib import Path

from jobcopilot import cli
from jobcopilot.models import Company
from jobcopilot.registry.store import STATE_FIELDS, merge_state, read_companies, write_companies


def _main_rows():
    return [
        Company(slug="ashby:ramp", name="Ramp", ats="ashby", board="ramp", found_via="commoncrawl", tier=2),
        Company(slug="ashby:qonto", name="Qonto", ats="ashby", board="qonto", found_via="manual",
                sponsor_nl=True, tier=1),
        Company(slug="lever:newco", name="NewCo", ats="lever", board="newco", found_via="commoncrawl"),  # new on main
    ]


def _state_rows():
    return [
        Company(slug="ashby:ramp", name="ramp", ats="ashby", board="ramp", tier=1, last_ok="2026-10-13T17:41:00Z",
                last_job_count=40, last_pass_count=12, days_without_pass=0, consecutive_failures=0),
        Company(slug="ashby:qonto", name="qonto", ats="ashby", board="qonto", sponsor_nl=False, tier=1,
                last_ok="2026-10-13T17:41:00Z", last_job_count=55, last_pass_count=20),
        Company(slug="greenhouse:gone", name="Gone", ats="greenhouse", board="gone", tier=1),  # removed on main
    ]


def test_identity_from_main_state_from_data_branch():
    merged, counts = merge_state(_main_rows(), _state_rows())
    by = {c.slug: c for c in merged}
    assert by["ashby:ramp"].name == "Ramp"                  # name fixed on main survives
    assert by["ashby:ramp"].tier == 1 and by["ashby:ramp"].last_job_count == 40   # run state kept
    assert by["ashby:qonto"].sponsor_nl is True            # sponsor flag from main survives
    assert "greenhouse:gone" not in by                      # removed on main stays removed
    assert by["lever:newco"].found_via == "commoncrawl"     # new board on main is kept
    assert counts == {"registry": 3, "state_applied": 2, "new": 1, "dropped": 1}


def test_only_state_fields_are_copied():
    assert set(STATE_FIELDS) == {"tier", "last_ok", "last_job_count", "last_pass_count",
                                 "days_without_pass", "consecutive_failures"}


def test_merge_state_command(tmp_path):
    write_companies(tmp_path / "companies.csv", _main_rows())
    write_companies(tmp_path / "state.csv", _state_rows())
    assert cli.main(["merge-state", "--state", str(tmp_path / "state.csv"), "--data-dir", str(tmp_path)]) == 0
    by = {c.slug: c for c in read_companies(tmp_path / "companies.csv")}
    assert by["ashby:ramp"].name == "Ramp" and by["ashby:ramp"].tier == 1


def test_workflow_merges_state_instead_of_overwriting_the_registry():
    text = Path(".github/workflows/collect.yml").read_text(encoding="utf-8")
    assert "jobcopilot merge-state --state" in text
    assert "checkout FETCH_HEAD -- data" not in text
