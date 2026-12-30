"""Employer watchlist: boards that post the work the owner wants.

Built from the data, never from a hand-written list: a board joins when one of its live S0-pass jobs
reaches the APPLY NOW line on fit_score. data/watchlist.json remembers every such board (first and last
day seen with a match, best score, an example title). The best `max_boards` with a match in the current
run are read on every run. Feeds are not boards and never join.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

FILE = "watchlist.json"


class Watch:
    """Gathers matches while the jobs stream past."""

    def __init__(self, line: float):
        self.line = line
        self.now: dict[str, dict] = {}   # "ats:board" -> best score, count, example title, company

    def add(self, job) -> None:
        if job.ats == "feed" or job.status != "live" or not job.s0_pass or job.fit_score < self.line:
            return
        key = f"{job.ats}:{job.board}".lower()
        row = self.now.setdefault(key, {"best": 0.0, "matches": 0, "title": "", "company": job.company})
        row["matches"] += 1
        if job.fit_score > row["best"]:
            row["best"], row["title"] = job.fit_score, job.title

    def top(self, max_boards: int) -> set[tuple[str, str]]:
        """(ats, board) of the boards to read every run: best score first, then the number of matches."""
        ranked = sorted(self.now, key=lambda k: (-self.now[k]["best"], -self.now[k]["matches"], k))
        return {tuple(k.split(":", 1)) for k in ranked[:max(0, max_boards)]}

    def save(self, data_dir: Path, today: str) -> int:
        """Merge this run into data/watchlist.json; returns the number of boards remembered."""
        path = data_dir / FILE
        known = load(data_dir)
        for key, row in self.now.items():
            old = known.get(key, {})
            known[key] = {"company": row["company"] or old.get("company", ""), "first": old.get("first") or today,
                          "last": today, "best": round(max(row["best"], float(old.get("best", 0.0))), 4),
                          "matches": row["matches"], "title": row["title"] or old.get("title", "")}
        for key, row in known.items():
            if key not in self.now:
                row["matches"] = 0   # remembered, nothing open that matches right now
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(known, ensure_ascii=False, sort_keys=True, indent=0), encoding="utf-8")
        os.replace(tmp, path)
        return len(known)


def load(data_dir: Path) -> dict[str, dict]:
    path = data_dir / FILE
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}
