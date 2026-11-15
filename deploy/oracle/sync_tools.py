"""Small helpers for .github/workflows/sync-oracle.yml. Standard library only, no jobcopilot import,
so the workflow needs no install step.

    sync_tools.py newer A.json B.json    exit 0 when run health A finished after run health B
    sync_tools.py age-hours A.json       whole hours since run health A finished (999999 when unknown)
    sync_tools.py count-labels F.csv     "N jobs labelled (apply a, maybe m, no n), R rows"
    sync_tools.py not-shorter NEW OLD    exit 0 when NEW has at least as many non-empty lines as OLD
    sync_tools.py hours-since STAMP      whole hours since an ISO timestamp (999999 when empty or unreadable)
"""

from __future__ import annotations

import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

UNKNOWN_AGE = 999_999


def finished(path: Path) -> datetime | None:
    """The `finished` time of a run_health.json; None when the file is missing, torn or has none."""
    try:
        stamp = json.loads(path.read_text(encoding="utf-8")).get("finished") or ""
        when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except (OSError, ValueError, AttributeError):
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def newer(a: Path, b: Path) -> bool:
    fa, fb = finished(a), finished(b)
    return fa is not None and (fb is None or fa > fb)


def age_hours(path: Path, now: datetime | None = None) -> int:
    when = finished(path)
    if when is None:
        return UNKNOWN_AGE
    return max(0, int(((now or datetime.now(timezone.utc)) - when).total_seconds() // 3600))


def count_labels(path: Path) -> str:
    """Latest label per job id, the same rule as jobcopilot.site.store.read_labels."""
    latest: dict[str, str] = {}
    rows = 0
    with path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            rows += 1
            jid = (row.get("job_id") or "").strip()
            if jid and row.get("label") in ("apply", "maybe", "no"):
                latest[jid] = row["label"]
    n = {k: sum(1 for v in latest.values() if v == k) for k in ("apply", "maybe", "no")}
    return f"{len(latest)} jobs labelled (apply {n['apply']}, maybe {n['maybe']}, no {n['no']}), {rows} rows"


def lines(path: Path) -> int:
    try:
        return sum(1 for line in path.read_text(encoding="utf-8", errors="replace").split("\n") if line.strip())
    except OSError:
        return 0


def not_shorter(new: Path, old: Path) -> bool:
    """Append-only files (labels, decisions) never lose lines: a shorter copy is a damaged one."""
    return lines(new) >= lines(old)


def hours_since(stamp: str, now: datetime | None = None) -> int:
    try:
        when = datetime.fromisoformat((stamp or "").strip().replace("Z", "+00:00"))
    except ValueError:
        return UNKNOWN_AGE
    when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
    return max(0, int(((now or datetime.now(timezone.utc)) - when).total_seconds() // 3600))


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[0] == "newer":
        return 0 if newer(Path(argv[1]), Path(argv[2])) else 1
    if len(argv) == 2 and argv[0] == "age-hours":
        print(age_hours(Path(argv[1])))
        return 0
    if len(argv) == 2 and argv[0] == "count-labels":
        print(count_labels(Path(argv[1])))
        return 0
    if len(argv) == 3 and argv[0] == "not-shorter":
        return 0 if not_shorter(Path(argv[1]), Path(argv[2])) else 1
    if len(argv) == 2 and argv[0] == "hours-since":
        print(hours_since(argv[1]))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
