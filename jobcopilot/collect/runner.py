"""M2 collector runner: read the registry, fetch boards, merge with yesterday's jobs, write data/.

Freshness rule (ARCHITECTURE section 4): absent = gone only after a SUCCESSFUL fetch. A board
that fails, is skipped by the circuit breaker, or is not in this run's rotation keeps its jobs.
"""

from __future__ import annotations

import json
import os
import threading
import time
import zlib
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import httpx

from jobcopilot.collect import ats as ats_adapters
from jobcopilot.collect.common import TIMEOUT, BoardError
from jobcopilot.collect import feeds as feed_adapters
from jobcopilot.collect.feeds.base import expire_feed_jobs
from jobcopilot.collect.feeds.keyed import MissingKey
from jobcopilot.models import Ats, Company, Job, RunHealth
from jobcopilot.registry.store import read_companies, write_companies

# Engineering defaults for politeness and resilience. They are not measured facts; tune here.
MAX_WORKERS = 8
PER_HOST = 2            # concurrent requests per ATS host
RETRIES = 2             # extra attempts after a transient failure (network, 429, 5xx)
BACKOFF_SECONDS = 2.0   # wait before retry n is BACKOFF_SECONDS * 2 ** (n - 1)
BREAKER_THRESHOLD = 5   # transient failures on one ATS host before its remaining boards are skipped
ROTATION_DAYS = 7       # tier-2 boards are read once per this many days

FetchFn = Callable[[str, str, httpx.Client | None], list[Job]]


def _now_iso(now: datetime) -> str:
    return now.astimezone(timezone.utc).replace(microsecond=0).isoformat()


# ---------------------------------------------------------------- files
# companies.csv is read and written by jobcopilot/registry/store.py only.

def load_jobs(path: Path) -> list[Job]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as fh:
        return [Job.from_dict(json.loads(line)) for line in fh if line.strip()]


def save_jobs(path: Path, jobs: list[Job]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        for j in sorted(jobs, key=lambda j: j.id):
            fh.write(json.dumps(j.to_dict(), ensure_ascii=False, sort_keys=True) + "\n")
    os.replace(tmp, path)


def save_health(path: Path, health: RunHealth) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(asdict(health), fh, ensure_ascii=False, indent=1, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)


# ---------------------------------------------------------------- selection

def in_rotation(company: Company, now: datetime) -> bool:
    """Tier 1 every run; tier 2 on one day in ROTATION_DAYS, fixed per slug (crc32 is stable across runs)."""
    if company.tier <= 1:
        return True
    return zlib.crc32(company.slug.encode("utf-8")) % ROTATION_DAYS == now.date().toordinal() % ROTATION_DAYS


# ---------------------------------------------------------------- fetching

@dataclass
class _Breaker:
    threshold: int
    failures: dict[str, int] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def is_open(self, host: str) -> bool:
        with self.lock:
            return self.failures.get(host, 0) >= self.threshold

    def record(self, host: str, transient_failure: bool) -> None:
        with self.lock:
            if transient_failure:
                self.failures[host] = self.failures.get(host, 0) + 1
            else:
                self.failures[host] = 0


@dataclass
class BoardResult:
    company: Company
    jobs: list[Job] | None = None   # None = not read successfully; never confuse with []
    error: str = ""
    skipped: str = ""               # a keyed feed without its key: "reed: missing REED_API_KEY"


def _host(company: Company) -> str:
    """Breaker and rate-limit key: one per ATS host, but one per feed (feeds are unrelated hosts)."""
    return company.slug if company.ats == Ats.FEED.value else company.ats


def feed_boards() -> list[Company]:
    """Layer B feeds (keyless and keyed) as pseudo-boards. They live in code, not in companies.csv,
    and are read every run; a keyed feed without its key is skipped and reported."""
    return [Company(slug=f"feed:{name}", name=name, ats=Ats.FEED.value, board=name, tier=1)
            for name in sorted({*feed_adapters.FEEDS, *feed_adapters.KEYED_FEEDS})]


def fetch_board(company: Company, fetch: FetchFn, client: httpx.Client | None, breaker: _Breaker,
                host_limits: dict[str, threading.Semaphore], sleep: Callable[[float], None]) -> BoardResult:
    host = _host(company)
    for attempt in range(RETRIES + 1):
        if breaker.is_open(host):
            return BoardResult(company, error=f"circuit open for {host}")
        try:
            with host_limits[host]:
                jobs = fetch(company.ats, company.board, client)
        except MissingKey as exc:
            return BoardResult(company, skipped=str(exc))
        except BoardError as exc:
            breaker.record(host, exc.retryable)
            if exc.retryable and attempt < RETRIES:
                sleep(BACKOFF_SECONDS * 2 ** attempt)
                continue
            return BoardResult(company, error=str(exc))
        except Exception as exc:  # an adapter bug must fail one board, not the run
            return BoardResult(company, error=f"unexpected {type(exc).__name__}: {exc}")
        breaker.record(host, False)
        return BoardResult(company, jobs=jobs)
    raise AssertionError("unreachable")


def _default_fetch(ats: str, board: str, client: httpx.Client | None) -> list[Job]:
    if ats == Ats.FEED.value and board in feed_adapters.KEYED_FEEDS:
        return feed_adapters.KEYED_FEEDS[board](client)
    if ats == Ats.FEED.value:
        return feed_adapters.FEEDS[board](client=client)
    return ats_adapters.fetch(ats, board, client=client)


# ---------------------------------------------------------------- run

def run(data_dir: Path, *, now: datetime | None = None, fetch: FetchFn | None = None,
        sleep: Callable[[float], None] = time.sleep, demote_after_days: int | None = None,
        use_feeds: bool = False, judge: Callable[[list[Job]], None] | None = None,
        unverified_days: int | None = None) -> RunHealth:
    """`judge` sets s0_pass on freshly fetched board jobs before company stats and tiers are updated."""
    now = now or datetime.now(timezone.utc)
    stamp = _now_iso(now)
    fetch = fetch or _default_fetch
    if demote_after_days is None or unverified_days is None:
        from jobcopilot import config
        freshness = config.preferences()["freshness"]
        if demote_after_days is None:
            demote_after_days = int(freshness["board_demote_after_days"])
        if unverified_days is None:
            unverified_days = int(freshness.get("board_job_unverified_days", 8))

    companies = read_companies(data_dir / "companies.csv")
    previous = load_jobs(data_dir / "jobs_live.jsonl")
    health = RunHealth(run_id=now.strftime("%Y%m%dT%H%M%SZ"), started=stamp)

    due = [c for c in companies if c.ats in ats_adapters.ADAPTERS and in_rotation(c, now)]
    feeds = feed_boards() if use_feeds else []
    due += feeds
    breaker = _Breaker(BREAKER_THRESHOLD)
    host_limits = {_host(c): threading.Semaphore(PER_HOST) for c in due}

    with httpx.Client(timeout=TIMEOUT, follow_redirects=True) as client:
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
            results = list(pool.map(lambda c: fetch_board(c, fetch, client, breaker, host_limits, sleep), due))

    if judge:
        judge([j for r in results if r.jobs and r.company.ats != Ats.FEED.value for j in r.jobs])
    ok_boards: dict[tuple[str, str], BoardResult] = {}
    for r in results:
        c = r.company
        if r.skipped:
            health.skipped.append(r.skipped)
            continue
        stats = health.per_ats.setdefault(c.ats, {"ok": 0, "failed": 0, "jobs": 0})
        if r.jobs is None:
            c.consecutive_failures += 1
            stats["failed"] += 1
            health.boards_failed.append(f"{c.slug}: {r.error}")
            continue
        ok_boards[(c.ats, c.board.lower())] = r
        stats["ok"] += 1
        stats["jobs"] += len(r.jobs)
        health.boards_ok += 1
        if c.ats != Ats.FEED.value:
            _update_company(c, r.jobs, now, demote_after_days)

    merged, closed = merge(previous, ok_boards, stamp)
    # Feed jobs are not closed by absence (a feed shows a window, not the whole board): they expire by age.
    expired = expire_feed_jobs(merged, today=now.astimezone(timezone.utc).date())
    expired_ids = {j.id for j in expired}
    merged = [j for j in merged if j.id not in expired_ids]
    closed += len(expired)
    # A kept board job (board failed, breaker open, or not in rotation) is closed once no successful
    # read has confirmed it for `unverified_days`. Without this, a board that always fails keeps its
    # jobs for ever (Workable answers 429 to cloud IPs on every scheduled run).
    stale = unverified_board_jobs(merged, today=now.astimezone(timezone.utc).date(), days=unverified_days)
    stale_ids = {j.id for j in stale}
    merged = [j for j in merged if j.id not in stale_ids]
    closed += len(stale)
    health.jobs_seen = sum(len(r.jobs) for r in ok_boards.values())
    health.jobs_live = len(merged)
    health.jobs_closed = closed
    health.boards_failed.sort()
    health.skipped.sort()
    health.finished = _now_iso(datetime.now(timezone.utc))

    save_jobs(data_dir / "jobs_live.jsonl", merged)
    write_companies(data_dir / "companies.csv", companies)
    save_health(data_dir / "run_health.json", health)
    return health


def unverified_board_jobs(jobs: list[Job], *, today, days: int) -> list[Job]:
    """Board jobs (not feeds) whose last successful read is more than `days` days before `today`.
    A job without a last_seen date is left alone: there is nothing to measure."""
    out = []
    for j in jobs:
        if j.ats == Ats.FEED.value or not j.last_seen:
            continue
        try:
            seen = datetime.fromisoformat(j.last_seen.replace("Z", "+00:00")).date()
        except ValueError:
            continue
        if (today - seen).days > days:
            out.append(j)
    return out


def merge(previous: list[Job], ok_boards: dict[tuple[str, str], BoardResult], stamp: str) -> tuple[list[Job], int]:
    """Jobs of successfully read boards are replaced by the fresh fetch; all other jobs are kept.
    Feed boards are the exception: their absent jobs are kept too and left to `expire_feed_jobs`."""
    prev_by_id = {j.id: j for j in previous}
    out: dict[str, Job] = {}
    for j in previous:
        if (j.ats, j.board.lower()) not in ok_boards or j.ats == Ats.FEED.value:
            out[j.id] = j
    fresh_ids: set[str] = set()
    for r in ok_boards.values():
        for j in r.jobs:
            old = prev_by_id.get(j.id)
            j.first_seen = (old.first_seen if old and old.first_seen else stamp)
            j.last_seen = stamp
            if r.company.ats != Ats.FEED.value:
                j.company = r.company.name or j.company
            out[j.id] = j
            fresh_ids.add(j.id)
    closed = sum(1 for j in previous if (j.ats, j.board.lower()) in ok_boards and j.ats != Ats.FEED.value
                 and j.id not in fresh_ids)
    return list(out.values()), closed


def _update_company(c: Company, jobs: list[Job], now: datetime, demote_after_days: int) -> None:
    passes = sum(1 for j in jobs if j.s0_pass)
    if passes:
        c.days_without_pass = 0
    elif c.last_ok:
        # Calendar days, so two runs a day add 1 per day, not 0 (12 hours floors to 0 days).
        elapsed = (now.astimezone(timezone.utc).date() - datetime.fromisoformat(c.last_ok).date()).days
        c.days_without_pass += max(0, elapsed)
    c.last_ok = _now_iso(now)
    c.last_job_count = len(jobs)
    c.last_pass_count = passes
    c.consecutive_failures = 0
    # Tiers move with results (ARCHITECTURE section 4).
    if passes and c.tier > 1:
        c.tier = 1
    elif c.tier <= 1 and c.days_without_pass >= demote_after_days:
        c.tier = 2
