"""Starter boards from config/seed_boards.csv (tier 1, found_via=manual)."""

from __future__ import annotations

import csv
from pathlib import Path

import httpx

from jobcopilot.collect.ats import ADAPTERS
from jobcopilot.models import Company
from jobcopilot.registry.verify import board_job_count

SEED_PATH = Path(__file__).resolve().parents[2] / "config" / "seed_boards.csv"


def load_seed(path: Path = SEED_PATH) -> list[Company]:
    out = []
    with path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            ats, board = row["ats"].strip().lower(), row["board"].strip()
            if ats not in ADAPTERS:
                raise ValueError(f"seed_boards.csv: unknown ats {ats!r}")
            out.append(Company(slug=f"{ats}:{board.lower()}", name=row["name"].strip(), ats=ats, board=board,
                               country_hq=row.get("country_hq", "").strip().upper(), tier=1, found_via="manual"))
    return out


def verify_seed(seed: list[Company], client: httpx.Client) -> tuple[list[Company], list[str]]:
    """(verified companies, "slug: reason" for each board that did not answer)."""
    ok, failed = [], []
    for c in seed:
        count = board_job_count(c.ats, c.board, client)
        if count is None:
            failed.append(f"{c.slug}: board did not answer")
        else:
            c.last_job_count = count
            ok.append(c)
    return ok, failed
