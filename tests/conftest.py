"""Shared test setup."""

import pytest


@pytest.fixture(autouse=True)
def _no_real_feedback(tmp_path, monkeypatch):
    """Tests never read the repository's own labels or a stray events.jsonl: the collector learns from
    both (match/learn.py), so a run in a test would otherwise depend on the owner's labels."""
    monkeypatch.setenv("JOBCOPILOT_LABELS_PATH", str(tmp_path / "no_labels.csv"))
    monkeypatch.setenv("JOBCOPILOT_EVENTS_PATH", str(tmp_path / "no_events.jsonl"))
