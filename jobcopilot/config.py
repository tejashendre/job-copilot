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


def separate_markets(prefs: dict | None = None) -> set[str]:
    """Markets kept apart from every other list (preferences apply_queue.separate_markets), as ISO codes."""
    cfg = (prefs or preferences()).get("apply_queue") or {}
    return {str(c).upper() for c in cfg.get("separate_markets") or []}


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


def answers() -> dict:
    """The owner's standard form answers and contact lines (config/answers.yaml); {} when the file is absent."""
    try:
        return load_yaml("answers.yaml")
    except FileNotFoundError:
        return {}


def network() -> dict:
    """config/network.yaml: shared backgrounds for the warm-path finder. Absent file: no backgrounds."""
    path = CONFIG_DIR / "network.yaml"
    return (load_yaml("network.yaml") or {}) if path.exists() else {}


def target_profile() -> dict:
    """Desired work, technical core and cold-sales wording, and the thresholds (config/target_profile.yaml)."""
    return load_yaml("target_profile.yaml")


def portfolio() -> list[dict]:
    """Evidence items for interview picks, each with its evidence type (config/portfolio.yaml)."""
    return list(load_yaml("portfolio.yaml").get("projects") or [])


def eligibility_assumption() -> str:
    """What to assume for a market still `unknown` (config/eligibility.yaml); `unknown` when not set."""
    return str(load_yaml("eligibility.yaml").get("assume_when_unknown") or "unknown")


def eligibility_apply_when_silent() -> bool:
    """Owner's choice (config/eligibility.yaml): apply where the posting says nothing about visas. Default off."""
    return bool(load_yaml("eligibility.yaml").get("apply_when_posting_silent", False))


def eligibility_status() -> dict[str, str]:
    """Owner's right to work per market (config/eligibility.yaml). Missing markets are `unknown`."""
    return {str(k).upper(): str(v) for k, v in (load_yaml("eligibility.yaml").get("status_by_market") or {}).items()}


def triage_rules() -> dict:
    """S2 soft-requirement guard patterns (config/triage_rules.yaml); {} when the file is absent."""
    return load_yaml("triage_rules.yaml") if (CONFIG_DIR / "triage_rules.yaml").exists() else {}


def role_families() -> dict:
    """Primary job families (config/role_families.yaml); {} when the file is absent."""
    return load_yaml("role_families.yaml") if (CONFIG_DIR / "role_families.yaml").exists() else {}
