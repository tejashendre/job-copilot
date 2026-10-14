"""M2 collector runner: read the registry, fetch boards, merge with yesterday's jobs, write data/.

Freshness rule (ARCHITECTURE section 4): absent = gone only after a SUCCESSFUL fetch. A board
that fails, is skipped by the circuit breaker, or is not in this run's rotation keeps its jobs.
"""

from __future__ import annotations

import json
import math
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
from jobcopilot.models import Ats, Company, Job, RunHealth, Status
from jobcopilot.registry.store import read_companies, write_companies

# Engineering defaults for politeness and resilience. They are not measured facts; tune here.
MAX_WORKERS = 8
PER_HOST = 2            # concurrent requests per ATS host
RETRIES = 2             # extra attempts after a transient failure (network, 429, 5xx)
BACKOFF_SECONDS = 2.0   # wait before retry n is BACKOFF_SECONDS * 2 ** (n - 1)
BREAKER_THRESHOLD = 5   # transient failures on one ATS host before its remaining boards are skipped
ROTATION_DAYS = 7       # tier-2 boards are read once per this many days
# Minimum seconds between request starts per host. Recruitee tripped the breaker on GitHub Actions
# (run 38408726584, 206 boards failed); its limit is not published, so 1 request/s is a polite guess.
HOST_PACE_SECONDS = {Ats.RECRUITEE.value: 1.0}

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


# What the working file keeps of an S0-dropped job: enough for absent = closed (ats, board, last_seen),
# the unverified-job expiry, first_seen and repost detection (company, title, location_raw), plus the
# fields Job needs to be built. About half the live jobs are dropped, and nothing else reads them.
MINIMAL_FIELDS = ("id", "ats", "board", "external_id", "company", "title", "url", "location_raw",
                  "first_seen", "last_seen", "status", "s0_reason")


def is_dropped(job: Job) -> bool:
    """S0 dropped the job (it carries a reason). Such a job is kept as a minimal record only."""
    return not job.s0_pass and bool(job.s0_reason)


def record(job: Job) -> dict:
    """The working-file line for a job: the full record, or the minimal one for an S0 drop."""
    if is_dropped(job):
        return {f: getattr(job, f) for f in MINIMAL_FIELDS}
    return job.to_dict()


def save_jobs(path: Path, jobs: list[Job]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        for j in sorted(jobs, key=lambda j: j.id):
            fh.write(json.dumps(record(j), ensure_ascii=False, sort_keys=True) + "\n")
    os.replace(tmp, path)


def save_health(path: Path, health: RunHealth) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(asdict(health), fh, ensure_ascii=False, indent=1, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)


# ---------------------------------------------------------------- selection

def interleave_by_host(boards: list[Company]) -> list[Company]:
    """Round-robin across hosts. companies.csv is sorted by slug, so in file order the workers queue
    on one host's PER_HOST limit at a time and a whole block of one ATS hits it back to back."""
    groups: dict[str, list[Company]] = {}
    for c in boards:
        groups.setdefault(_host(c), []).append(c)
    out: list[Company] = []
    queues = list(groups.values())
    for i in range(max((len(q) for q in queues), default=0)):
        out += [q[i] for q in queues if i < len(q)]
    return out


def assign_tiers(companies: list[Company], jobs: list[Job], max_tier1: int) -> int:
    """Tier 1 = boards whose best S1 score (live S0-pass jobs) is in the top quarter of scored boards,
    at most `max_tier1`, plus every hand-picked board (`found_via == "manual"`, Tejas's own target
    companies from config/seed_boards.csv), which is read every run whatever its score.
    Every other board is tier 2. Needs S1 scores. Returns the tier-1 count."""
    best: dict[tuple[str, str], float] = {}
    for j in jobs:
        if j.ats == Ats.FEED.value or not j.s0_pass or j.status != Status.LIVE.value:
            continue
        key = (j.ats, j.board.lower())
        best[key] = max(best.get(key, j.s1_score), j.s1_score)
    ranked = sorted(best, key=lambda k: (-best[k], k))
    top = set(ranked[:min(math.ceil(len(ranked) / 4), max_tier1)])
    for c in companies:
        c.tier = 1 if (c.ats, c.board.lower()) in top or c.found_via == "manual" else 2
    return sum(c.tier == 1 for c in companies)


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
    reasons: dict[str, str] = field(default_factory=dict)   # host -> why it opened, for run health
    lock: threading.Lock = field(default_factory=threading.Lock)

    def is_open(self, host: str) -> bool:
        with self.lock:
            return self.failures.get(host, 0) >= self.threshold

    def record(self, host: str, transient_failure: bool, error: str = "", board: str = "") -> None:
        with self.lock:
            if transient_failure:
                self.failures[host] = self.failures.get(host, 0) + 1
                if self.failures[host] == self.threshold:
                    self.reasons[host] = f"{self.threshold} transient failures in a row; last {board}: {error}"
            else:
                self.failures[host] = 0


class _Pacer:
    """Spaces request starts per host by HOST_PACE_SECONDS; hosts without an entry are not paced."""

    def __init__(self, pace: dict[str, float], sleep: Callable[[float], None], clock: Callable[[], float] = time.monotonic):
        self.pace, self.sleep, self.clock = pace, sleep, clock
        self.next_slot: dict[str, float] = {}
        self.lock = threading.Lock()

    def wait(self, host: str) -> None:
        gap = self.pace.get(host, 0.0)
        if gap <= 0:
            return
        with self.lock:  # reserve the next slot, then sleep outside the lock
            now = self.clock()
            slot = max(now, self.next_slot.get(host, now))
            self.next_slot[host] = slot + gap
        if slot > now:
            self.sleep(slot - now)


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
                host_limits: dict[str, threading.Semaphore], sleep: Callable[[float], None],
                pacer: _Pacer | None = None) -> BoardResult:
    host = _host(company)
    for attempt in range(RETRIES + 1):
        if breaker.is_open(host):
            return BoardResult(company, error=f"circuit open for {host}")
        try:
            with host_limits[host]:
                if pacer:
                    pacer.wait(host)
                jobs = fetch(company.ats, company.board, client)
        except MissingKey as exc:
            return BoardResult(company, skipped=str(exc))
        except BoardError as exc:
            breaker.record(host, exc.retryable, str(exc), company.board)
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
    due = interleave_by_host(due + feeds)
    breaker = _Breaker(BREAKER_THRESHOLD)
    pacer = _Pacer(HOST_PACE_SECONDS, sleep)
    host_limits = {_host(c): threading.Semaphore(PER_HOST) for c in due}

    with httpx.Client(timeout=TIMEOUT, follow_redirects=True) as client:
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
            results = list(pool.map(lambda c: fetch_board(c, fetch, client, breaker, host_limits, sleep, pacer), due))
    health.breakers = dict(sorted(breaker.reasons.items()))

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
    # Tiers move with results (ARCHITECTURE section 4). Promotion needs S1 scores, so it happens in
    # assign_tiers after the pipeline scores; promoting on any S0 pass made almost every board tier 1.
    if c.tier <= 1 and c.days_without_pass >= demote_after_days:
        c.tier = 2
