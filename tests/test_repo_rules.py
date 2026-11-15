"""The owner's rules that a machine can check on every pull request (CLAUDE.md): no em dash, no secret,
no tracked .env, every Python file compiles. Runs with the normal test job, so it costs no extra minutes."""

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TEXT = {".py", ".md", ".yaml", ".yml", ".sh", ".html", ".toml", ".conf", ".service", ".timer", ".example", ".txt", ".csv"}
# Real postings and employer names are data, quoted as found.
DATA = ("tests/fixtures/", "data/", "config/eval_labels.csv", "config/seed_boards.csv")


def tracked() -> list[Path]:
    try:
        out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    return [ROOT / line for line in out.splitlines() if line]


def own_text(paths):
    for p in paths:
        rel = p.relative_to(ROOT).as_posix()
        if p.suffix in TEXT and p.exists() and not rel.startswith(DATA) and rel not in DATA:
            yield rel, p.read_text(encoding="utf-8", errors="replace")


def test_no_em_dash_in_code_docs_or_config():
    bad = [rel for rel, text in own_text(tracked()) if "\u2014" in text]
    assert not bad, f"em dash (U+2014) in: {bad}"


SECRETS = [r"sk-[A-Za-z0-9]{20,}", r"gsk_[A-Za-z0-9]{20,}", r"AIza[0-9A-Za-z_\-]{30,}", r"ghp_[A-Za-z0-9]{30,}",
           r"AKIA[0-9A-Z]{16}", r"-----BEGIN [A-Z ]*PRIVATE KEY-----", r"\b\d{8,10}:AA[A-Za-z0-9_\-]{30,}"]


def test_no_secret_shaped_string_is_tracked():
    pattern = re.compile("|".join(SECRETS))
    bad = [rel for rel, text in own_text(tracked()) if pattern.search(text)]
    assert not bad, f"something shaped like a key in: {bad}"


def test_env_file_is_never_tracked():
    names = {p.relative_to(ROOT).as_posix() for p in tracked()}
    assert ".env" not in names and not any(n.endswith("/.env") for n in names)


def test_every_python_file_compiles():
    for p in tracked():
        if p.suffix == ".py" and p.exists():
            compile(p.read_text(encoding="utf-8"), str(p), "exec")
