"""yc-oss discovery: resolve each hiring YC company's website to an ATS board by probing the 8 APIs."""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import httpx

from jobcopilot.collect.ats import ADAPTERS
from jobcopilot.collect.common import USER_AGENT, country_from_location
from jobcopilot.models import Company
from jobcopilot.registry.verify import board_job_count

YC_URL = "https://yc-oss.github.io/api/companies/all.json"
WORKERS = 24


def fetch_yc(client: httpx.Client) -> list[dict]:
    resp = client.get(YC_URL, headers={"User-Agent": USER_AGENT}, timeout=60)
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, list):
        raise ValueError("yc-oss: unexpected payload shape")
    return data


def domain_of(website: str) -> str:
    host = (urlparse(website if "//" in website else f"//{website}").hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def candidate_tokens(entry: dict) -> list[str]:
    """Board tokens worth probing: domain label first (most reliable), then name and YC slug."""
    domain = domain_of(entry.get("website", ""))
    raw = [domain.split(".")[0] if domain else "", entry.get("slug", ""), entry.get("name", "")]
    out: list[str] = []
    for r in raw:
        t = re.sub(r"[^a-z0-9-]+", "", r.lower().replace(" ", "-")).strip("-")
        if len(t) >= 3 and t not in out:
            out.append(t)
        squashed = re.sub(r"[^a-z0-9]+", "", r.lower())
        if len(squashed) >= 3 and squashed not in out:
            out.append(squashed)
    return out


def resolve(entry: dict, client: httpx.Client) -> Company | None:
    """First (ats, token) that answers with at least one job. A guessed token that answers with an
    empty board is not accepted: it could belong to an unrelated company."""
    for token in candidate_tokens(entry):
        for ats in ADAPTERS:
            count = board_job_count(ats, token, client)
            if count:
                return Company(
                    slug=f"{ats}:{token}", name=entry.get("name", token), ats=ats, board=token,
                    domain=domain_of(entry.get("website", "")),
                    country_hq=country_from_location(entry.get("all_locations", "")),
                    tier=2, found_via="yc", last_job_count=count)
    return None


def discover(entries: list[dict], client: httpx.Client, known: set[str], limit: int | None = None) -> list[Company]:
    """Hiring, active YC companies whose slug is not already in the registry."""
    todo = [e for e in entries if e.get("isHiring") and e.get("status") == "Active" and e.get("website")]
    if limit:
        todo = todo[:limit]
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        found = [c for c in pool.map(lambda e: resolve(e, client), todo) if c]
    unique: dict[str, Company] = {}
    for c in found:
        if c.slug not in known:
            unique.setdefault(c.slug, c)
    return list(unique.values())
