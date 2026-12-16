"""Public Workday links from the registry and the December recovery list."""

import csv
import json
from pathlib import Path

from jobcopilot import config
from jobcopilot.collect.ats.workday import public_url
from jobcopilot.collect.common import BoardError


def directory(folder: Path, view: str, query: str) -> dict:
    original = (config.CONFIG_DIR / "workday_manual.txt").read_text(encoding="utf-8").splitlines()
    boards = {"workday:" + board.lower(): (board, board.split(".")[0]) for board in original}
    pinned = set(boards)
    try:
        with (folder / "companies.csv").open(encoding="utf-8", newline="") as stream:
            for row in csv.DictReader(stream):
                if row.get("ats") == "workday" and row.get("board"):
                    boards["workday:" + row["board"].lower()] = (row["board"], row.get("name") or row["board"])
    except OSError:
        pass
    try:
        health = json.loads((folder / "run_health.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        health = {}
    issues = {}
    for entry in health.get("boards_failed", []):
        slug, _, reason = entry.partition(": ")
        if slug.startswith("workday:"):
            code = reason.split(" from ")[0]
            issues[slug.lower()] = {"HTTP 429": "Rate limited", "HTTP 404": "Page missing"}.get(code, "Read failed")
    for entry in health.get("skipped", []):
        if entry.startswith("workday:"):
            issues[entry.partition(": ")[0].lower()] = "Deferred"
    rows = []
    for slug, (board, name) in boards.items():
        if view == "latest" and slug not in issues:
            continue
        if view == "original" and slug not in pinned:
            continue
        if query.casefold() not in f"{name} {board}".casefold():
            continue
        try:
            url = public_url(board, "")
        except BoardError:
            continue
        rows.append((name, board, url, issues.get(slug, "")))
    rows.sort(key=lambda row: (row[0].casefold(), row[1]))
    return {"rows": rows, "view": view, "q": query, "finished": health.get("finished", ""),
            "active": "workday"}
