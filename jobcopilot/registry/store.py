"""Read and write data/companies.csv (one `Company` per row)."""

from __future__ import annotations

import csv
from dataclasses import fields
from pathlib import Path

from jobcopilot.models import Company

_BOOL = {"sponsor_uk", "sponsor_nl"}
_INT = {"tier", "last_job_count", "last_pass_count", "days_without_pass", "consecutive_failures"}


def read_companies(path: Path) -> list[Company]:
    if not path.exists():
        return []
    out = []
    with path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            kwargs = {}
            for f in fields(Company):
                raw = row.get(f.name)
                if raw is None or raw == "":
                    continue
                if f.name in _BOOL:
                    kwargs[f.name] = raw.strip().lower() in ("1", "true", "yes")
                elif f.name in _INT:
                    kwargs[f.name] = int(raw)
                else:
                    kwargs[f.name] = raw
            out.append(Company(**kwargs))
    return out


def write_companies(path: Path, companies: list[Company]) -> None:
    """Sorted by slug so diffs stay small."""
    path.parent.mkdir(parents=True, exist_ok=True)
    names = [f.name for f in fields(Company)]
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=names, lineterminator="\n")
        writer.writeheader()
        for c in sorted(companies, key=lambda c: c.slug):
            row = {n: getattr(c, n) for n in names}
            for n in _BOOL:
                row[n] = "true" if row[n] else "false"
            writer.writerow(row)
