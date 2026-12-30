"""yc-oss discovery: resolve each hiring YC company's website to an ATS board by probing the 8 APIs."""

from __future__ import annotations

import re
import logging
from concurrent.futures import ThreadPoolExecutor, TimeoutError, as_completed
from urllib.parse import urlparse

import httpx

from jobcopilot.collect.ats import ADAPTERS
from jobcopilot.collect.common import USER_AGENT, country_from_location
from jobcopilot.models import Company
from jobcopilot.registry.verify import board_job_count

YC_URL = "https://yc-oss.github.io/api/companies/all.json"
log = logging.getLogger("jobcopilot.registry")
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


BATCH = 100
BATCH_DEADLINE = 300  # seconds: a stalled connection must not block the whole run


def discover(entries: list[dict], client: httpx.Client, known: set[str], limit: int | None = None,
             on_batch=None) -> list[Company]:
    """Hiring, active YC companies whose slug is not already in the registry. `on_batch(found_so_far)`
    is called after every batch so a long run can save progress; a batch that stalls past the deadline
    is abandoned (its companies are simply not added)."""
    todo = [e for e in entries if e.get("isHiring") and e.get("status") == "Active" and e.get("website")]
    if limit:
        todo = todo[:limit]
    unique: dict[str, Company] = {}
    for i in range(0, len(todo), BATCH):
        pool = ThreadPoolExecutor(max_workers=WORKERS)
        futures = [pool.submit(resolve, e, client) for e in todo[i:i + BATCH]]
        try:
            for fut in as_completed(futures, timeout=BATCH_DEADLINE):
                c = fut.result()
                if c and c.slug not in known:
                    unique.setdefault(c.slug, c)
        except TimeoutError:
            log.warning("yc batch %d stalled past %ds: abandoned", i // BATCH, BATCH_DEADLINE)
        pool.shutdown(wait=False, cancel_futures=True)
        log.info("yc: %d/%d probed, %d boards found", min(i + BATCH, len(todo)), len(todo), len(unique))
        if on_batch:
            on_batch(list(unique.values()))
    return list(unique.values())
