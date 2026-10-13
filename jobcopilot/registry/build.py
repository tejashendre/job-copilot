"""Build data/companies.csv: seed boards plus yc-oss, merged with what is already there."""

from __future__ import annotations

import logging
from collections import Counter
from pathlib import Path

from jobcopilot.models import Company
from jobcopilot.registry import seed as seed_mod
from jobcopilot.registry import yc as yc_mod
from jobcopilot.registry.store import read_companies, write_companies
from jobcopilot.registry.verify import make_client

log = logging.getLogger("jobcopilot.registry")
COMPANIES_PATH = Path(__file__).resolve().parents[2] / "data" / "companies.csv"


def merge(existing: list[Company], new: list[Company]) -> list[Company]:
    """Existing rows win (they carry run stats); a seed row upgrades found_via to manual and tier to 1."""
    by_slug = {c.slug: c for c in existing}
    for c in new:
        cur = by_slug.get(c.slug)
        if cur is None:
            by_slug[c.slug] = c
        elif c.found_via == "manual":
            cur.found_via, cur.tier = "manual", 1
            cur.name = cur.name or c.name
            cur.country_hq = cur.country_hq or c.country_hq
    return list(by_slug.values())


def counts(companies: list[Company]) -> dict[str, dict[str, int]]:
    return {"ats": dict(sorted(Counter(c.ats for c in companies).items())),
            "found_via": dict(sorted(Counter(c.found_via for c in companies).items()))}


def format_counts(companies: list[Company]) -> str:
    c = counts(companies)
    lines = [f"registry: {len(companies)} boards"]
    lines += [f"  ats {k}: {v}" for k, v in c["ats"].items()]
    lines += [f"  found_via {k}: {v}" for k, v in c["found_via"].items()]
    return "\n".join(lines)


def build(path: Path = COMPANIES_PATH, *, use_yc: bool = True, yc_limit: int | None = None,
          seed_path: Path = seed_mod.SEED_PATH) -> list[Company]:
    existing = read_companies(path)
    with make_client() as client:
        seeded, failed = seed_mod.verify_seed(seed_mod.load_seed(seed_path), client)
        for f in failed:
            log.warning("seed board not written: %s", f)
        merged = merge(existing, seeded)
        if use_yc:
            entries = yc_mod.fetch_yc(client)
            log.info("yc-oss: %d companies listed", len(entries))
            base = merged
            known = {c.slug for c in base}
            merged = merge(base, yc_mod.discover(
                entries, client, known, yc_limit,
                on_batch=lambda found: write_companies(path, merge(base, found))))
    write_companies(path, merged)
    report = format_counts(merged)
    log.info("\n%s", report)
    print(report)
    return merged
