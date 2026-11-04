"""Loads the files in config/. Personal data lives there, never in code."""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"

VISA_RULE_FIELDS = ("country", "route", "threshold_eur_year", "employer_licence_required", "source", "checked_on", "status")


def load_yaml(name: str) -> dict:
    with open(CONFIG_DIR / name, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def preferences() -> dict:
    return load_yaml("preferences.yaml")


def visa_rules() -> list[dict]:
    rules = load_yaml("visa_rules.yaml").get("rules", [])
    for rule in rules:
        missing = [f for f in VISA_RULE_FIELDS if f not in rule]
        if missing:
            raise ValueError(f"visa rule {rule.get('country', '?')} is missing {missing}")
    return rules


def visa_signals() -> dict[str, list[str]]:
    """Positive and negative posting phrases (regular expressions) for the visa engine, layer 3."""
    signals = load_yaml("visa_rules.yaml").get("signals") or {}
    return {kind: list(signals.get(kind) or []) for kind in ("positive", "negative")}


def knockout_patterns() -> list[str]:
    """Regular expressions for required form questions that act as work-authorisation knockouts."""
    return list(load_yaml("visa_rules.yaml").get("knockout") or [])
