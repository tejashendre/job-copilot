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


# Fields a collect run writes. Everything else in a row (name, ATS, board, domain, found_via, sponsor
# flags) is registry identity, edited on main by slices and by the owner.
STATE_FIELDS = ("tier", "last_ok", "last_job_count", "last_pass_count", "days_without_pass",
                "consecutive_failures")


def merge_state(registry: list[Company], state: list[Company]) -> tuple[list[Company], dict[str, int]]:
    """Registry rows from main, run state from the data branch's copy of the same file.

    The registry decides which boards exist and what they are called: a row only in `state` was
    removed on main and is dropped; a row only in `registry` is new and keeps its own values.
    For rows in both, only STATE_FIELDS come from `state`. Overwriting the whole file with the
    data branch's copy once threw away every registry change made on main (names, new boards)."""
    by_slug = {c.slug: c for c in state}
    kept = 0
    for c in registry:
        s = by_slug.get(c.slug)
        if s is None:
            continue
        for f in STATE_FIELDS:
            setattr(c, f, getattr(s, f))
        kept += 1
    registry_slugs = {c.slug for c in registry}
    counts = {"registry": len(registry), "state_applied": kept, "new": len(registry) - kept,
              "dropped": sum(1 for c in state if c.slug not in registry_slugs)}
    return registry, counts
