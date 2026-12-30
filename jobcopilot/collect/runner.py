"""M2 collector runner: read the registry, fetch boards, merge with yesterday's jobs, write data/.

Freshness rule (ARCHITECTURE section 4): absent = gone only after a SUCCESSFUL fetch. A board
that fails, is skipped by the circuit breaker, or is not in this run's rotation keeps its jobs.

Memory (slice 4.5): the working file is never held in memory. Each board's jobs are judged and written
to a spill file as the board arrives; the merge then walks yesterday's file (sorted by id) and the spilled
jobs (an id -> offset index, sorted) side by side and writes the new file line by line.
"""

from __future__ import annotations

import html

import json
import math
import os
import threading
import time
import zlib
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import httpx

from jobcopilot.collect import ats as ats_adapters
from jobcopilot.collect.common import TIMEOUT, BoardError
from jobcopilot.collect import feeds as feed_adapters
from jobcopilot.collect.feeds.base import expire_feed_jobs, expiry_days
from jobcopilot.collect.feeds.keyed import MissingKey
from jobcopilot.models import STORED_DESCRIPTION_LIMIT, Ats, Company, Job, RunHealth, Status
from jobcopilot.registry.store import read_companies, write_companies

# Engineering defaults for politeness and resilience. They are not measured facts; tune here.
MAX_WORKERS = 8
PER_HOST = 2            # concurrent requests per ATS host
RETRIES = 2             # extra attempts after a transient failure (network, 429, 5xx)
BACKOFF_SECONDS = 2.0   # wait before retry n is BACKOFF_SECONDS * 2 ** (n - 1)
BREAKER_THRESHOLD = 5   # transient failures on one ATS host before its remaining boards are skipped
ROTATION_DAYS = 7       # tier-2 boards are read once per this many days
FAILURE_BACKOFF_AFTER = 5   # consecutive failed reads before a board backs off
FAILURE_BACKOFF_DAYS = 28   # a backed-off board is retried once in this many days
# Minimum seconds between request starts per host. Recruitee tripped the breaker on GitHub Actions
# (run 38408726584, 206 boards failed); its limit is not published, so 1 request/s is a polite guess.
HOST_PACE_SECONDS = {Ats.RECRUITEE.value: 1.0}
AHEAD = 4 * MAX_WORKERS  # boards fetched but not yet judged, at most (memory, slice 4.5)

FetchFn = Callable[[str, str, httpx.Client | None], list[Job]]


def _now_iso(now: datetime) -> str:
    return now.astimezone(timezone.utc).replace(microsecond=0).isoformat()


# ---------------------------------------------------------------- files
# companies.csv is read and written by jobcopilot/registry/store.py only.

def iter_jobs(path: Path):
    """The jobs of a JSONL file one at a time, in file order."""
    if not path.exists():
        return
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield Job.from_dict(json.loads(line))


def load_jobs(path: Path) -> list[Job]:
    return list(iter_jobs(path))


# What the working file keeps of an S0-dropped job: enough for absent = closed (ats, board, last_seen),
# the unverified-job expiry, first_seen and repost detection (company, title, location_raw), plus the
# fields Job needs to be built. About half the live jobs are dropped, and nothing else reads them.
MINIMAL_FIELDS = ("id", "ats", "board", "external_id", "company", "title", "url", "location_raw",
                  "first_seen", "last_seen", "status", "s0_reason")


def is_dropped(job: Job) -> bool:
    """S0 dropped the job (it carries a reason). Such a job is kept as a minimal record only."""
    return not job.s0_pass and bool(job.s0_reason)


def record(job: Job) -> dict:
    """The working-file line for a job: the full record with its description cut to STORED_DESCRIPTION_LIMIT,
    or the minimal one for an S0 drop."""
    if is_dropped(job):
        return {f: getattr(job, f) for f in MINIMAL_FIELDS}
    out = job.to_dict()
    out["description"] = out["description"][:STORED_DESCRIPTION_LIMIT]
    return out


def dumps(job: Job) -> str:
    """One working-file line, newline included."""
    return json.dumps(record(job), ensure_ascii=False, sort_keys=True) + "\n"


def minimal(d: dict) -> Job:
    """A Job from the minimal fields of a working-file line: enough for absent = closed, expiry and reposts."""
    return Job.from_dict({f: d[f] for f in MINIMAL_FIELDS if f in d})


def save_jobs(path: Path, jobs: list[Job]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        for j in sorted(jobs, key=lambda j: j.id):
            fh.write(dumps(j))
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


def note_best(best: dict[tuple[str, str], float], job: Job) -> None:
    """Record the job's S1 score as its board's best so far, for assign_tiers. Only live S0-pass board jobs count."""
    if job.ats == Ats.FEED.value or not job.s0_pass or job.status != Status.LIVE.value:
        return
    key = (job.ats, job.board.lower())
    best[key] = max(best.get(key, job.s1_score), job.s1_score)


def assign_tiers(companies: list[Company], jobs, max_tier1: int,
                 best: dict[tuple[str, str], float] | None = None,
                 watch: set[tuple[str, str]] | frozenset = frozenset()) -> int:
    """Tier 1 = boards whose best S1 score (live S0-pass jobs) is in the top quarter of scored boards,
    at most `max_tier1`, plus every hand-picked board (`found_via == "manual"`, the owner's own target
    companies from config/seed_boards.csv), which is read every run whatever its score.
    Every other board is tier 2. Needs S1 scores: from `jobs`, or as `best` collected with note_best
    while the jobs streamed past. Returns the tier-1 count."""
    if best is None:
        best = {}
        for j in jobs:
            note_best(best, j)
    ranked = sorted(best, key=lambda k: (-best[k], k))
    top = set(ranked[:min(math.ceil(len(ranked) / 4), max_tier1)])
    for c in companies:
        # `watch`: boards with a live job that matches the desired work (shortlist/watchlist.py)
        c.tier = 1 if (c.ats, c.board.lower()) in top or (c.ats, c.board.lower()) in watch or c.found_via == "manual" else 2
    return sum(c.tier == 1 for c in companies)


def in_rotation(company: Company, now: datetime) -> bool:
    """Tier 1 every run; tier 2 on one day in ROTATION_DAYS, fixed per slug (crc32 is stable across runs)."""
    slot = zlib.crc32(company.slug.encode("utf-8"))
    if company.consecutive_failures >= FAILURE_BACKOFF_AFTER:
        # A board that keeps failing (removed boards answer 404 for ever) is retried once in FAILURE_BACKOFF_DAYS;
        # one success resets the count. 618 of 4,422 boards failed on 14 Nov 2026, most of them 404.
        return slot % FAILURE_BACKOFF_DAYS == now.date().toordinal() % FAILURE_BACKOFF_DAYS
    if company.tier <= 1:
        return True
    return slot % ROTATION_DAYS == now.date().toordinal() % ROTATION_DAYS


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


def _breaker_key(company: Company) -> str:
    """Circuit-breaker key. Workday tenants are separate servers (`{tenant}.{wdN}.myworkdayjobs.com`),
    so one tenant's 429s must not skip the other tenants: on 17 and 18 Nov 2026 a few 429s on wd1
    tenants opened one shared `workday` breaker and 471 of the run's Workday boards were skipped.
    Concurrency and pacing stay per ATS (`_host`), so the total load on Workday is unchanged."""
    if company.ats == Ats.WORKDAY.value:
        return f"{company.ats}:{company.board.split('/', 1)[0]}"
    return _host(company)


def feed_boards() -> list[Company]:
    """Layer B feeds (keyless and keyed) as pseudo-boards. They live in code, not in companies.csv,
    and are read every run; a keyed feed without its key is skipped and reported."""
    return [Company(slug=f"feed:{name}", name=name, ats=Ats.FEED.value, board=name, tier=1)
            for name in sorted({*feed_adapters.FEEDS, *feed_adapters.KEYED_FEEDS})]


def fetch_board(company: Company, fetch: FetchFn, client: httpx.Client | None, breaker: _Breaker,
                host_limits: dict[str, threading.Semaphore], sleep: Callable[[float], None],
                pacer: _Pacer | None = None) -> BoardResult:
    host, key = _host(company), _breaker_key(company)
    for attempt in range(RETRIES + 1):
        if breaker.is_open(key):
            return BoardResult(company, error=f"circuit open for {key}")
        try:
            with host_limits[host]:
                if pacer:
                    pacer.wait(host)
                jobs = fetch(company.ats, company.board, client)
        except ats_adapters.workday.CollectionDeferred as exc:
            return BoardResult(company, skipped=f"{company.slug}: {exc}")
        except MissingKey as exc:
            return BoardResult(company, skipped=str(exc))
        except BoardError as exc:
            breaker.record(key, exc.retryable, str(exc), company.board)
            if exc.retryable and exc.retry_board and attempt < RETRIES:
                sleep(BACKOFF_SECONDS * 2 ** attempt)
                continue
            return BoardResult(company, error=str(exc))
        except Exception as exc:  # an adapter bug must fail one board, not the run
            return BoardResult(company, error=f"unexpected {type(exc).__name__}: {exc}")
        breaker.record(key, False)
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
        unverified_days: int | None = None, gone: Callable[[Job], None] | None = None) -> RunHealth:
    """`judge` sets s0_pass on each read board's or feed's fresh jobs before company stats and tiers are updated;
    a judged S0 drop is then kept as a minimal record. `gone` receives, as a minimal Job, every job of
    yesterday's file that this run closes (repost detection counts them)."""
    now = now or datetime.now(timezone.utc)
    stamp = _now_iso(now)
    today = now.astimezone(timezone.utc).date()
    fetch = fetch or _default_fetch
    if demote_after_days is None or unverified_days is None:
        from jobcopilot import config
        freshness = config.preferences()["freshness"]
        if demote_after_days is None:
            demote_after_days = int(freshness["board_demote_after_days"])
        if unverified_days is None:
            unverified_days = int(freshness.get("board_job_unverified_days", 8))
    feed_days = expiry_days()

    companies = read_companies(data_dir / "companies.csv")
    health = RunHealth(run_id=now.strftime("%Y%m%dT%H%M%SZ"), started=stamp)

    due = [c for c in companies if c.ats in ats_adapters.ADAPTERS and in_rotation(c, now)]
    feeds = feed_boards() if use_feeds else []
    # Vary the first Workday tenant each day so a time limit cannot always cut off the same tail.
    workday_boards = [c for c in due if c.ats == Ats.WORKDAY.value]
    if workday_boards:
        workday_boards.sort(key=lambda c: zlib.crc32(f"{today}:{_breaker_key(c)}".encode()))
        due = [c for c in due if c.ats != Ats.WORKDAY.value] + workday_boards
    due = interleave_by_host(due + feeds)
    breaker = _Breaker(BREAKER_THRESHOLD)
    pacer = _Pacer(HOST_PACE_SECONDS, sleep)
    host_limits = {_host(c): threading.Semaphore(PER_HOST) for c in due}

    jobs_path = data_dir / "jobs_live.jsonl"
    spill_path = data_dir / "jobs_fresh.tmp"
    index: dict[str, int] = {}             # fresh job id -> byte offset of its line in the spill file
    ok_boards: set[tuple[str, str]] = set()
    try:
        hooks = ats_adapters.workday.RequestPacer(budget_seconds=90 * 60).hooks()
        with httpx.Client(timeout=TIMEOUT, follow_redirects=True, event_hooks=hooks) as client, \
                ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool, open(spill_path, "wb") as spill:
            # Each board is judged and spilled as it arrives, then freed. At most AHEAD boards are fetched
            # ahead of the judge: when fetching outruns judging, finished boards would otherwise pile up.
            pending: set = set()
            for c in due:
                pending.add(pool.submit(fetch_board, c, fetch, client, breaker, host_limits, sleep, pacer))
                if len(pending) >= AHEAD:
                    done, pending = wait(pending, return_when=FIRST_COMPLETED)
                    for fut in done:
                        _take(fut.result(), health, ok_boards, index, spill, stamp, now, demote_after_days, judge)
                    del done
            for fut in as_completed(pending):
                _take(fut.result(), health, ok_boards, index, spill, stamp, now, demote_after_days, judge)
            del pending
        health.breakers = dict(sorted(breaker.reasons.items()))

        def keep(job: Job) -> bool:
            # Feed jobs are not closed by absence (a feed shows a window, not the whole board): they expire by age.
            # A kept board job (board failed, breaker open, or not in rotation) is closed once no successful
            # read has confirmed it for `unverified_days`. Without this, a board that always fails keeps its
            # jobs for ever (Workable answers 429 to cloud IPs on every scheduled run).
            return not (expire_feed_jobs([job], today=today, days=feed_days)
                        or unverified_board_jobs([job], today=today, days=unverified_days))

        health.jobs_live, health.jobs_closed = merge(jobs_path, spill_path, index, ok_boards, stamp, keep, gone)
    finally:
        spill_path.unlink(missing_ok=True)
    health.boards_failed.sort()
    health.skipped.sort()
    health.finished = _now_iso(datetime.now(timezone.utc))

    write_companies(data_dir / "companies.csv", companies)
    save_health(data_dir / "run_health.json", health)
    return health


def _take(r: BoardResult, health: RunHealth, ok_boards: set[tuple[str, str]], index: dict[str, int], spill,
          stamp: str, now: datetime, demote_after_days: int, judge) -> None:
    """Count one board's result, judge its jobs and append them to the spill file."""
    c = r.company
    if r.skipped:
        health.skipped.append(r.skipped)
        return
    stats = health.per_ats.setdefault(c.ats, {"ok": 0, "failed": 0, "jobs": 0})
    if r.jobs is None:
        c.consecutive_failures += 1
        stats["failed"] += 1
        health.boards_failed.append(f"{c.slug}: {r.error}")
        return
    if judge and r.jobs:
        judge(r.jobs)
    key = (c.ats, c.board.lower())
    if key not in ok_boards:
        health.jobs_seen += len(r.jobs)
    ok_boards.add(key)
    stats["ok"] += 1
    stats["jobs"] += len(r.jobs)
    health.boards_ok += 1
    if c.ats != Ats.FEED.value:
        _update_company(c, r.jobs, now, demote_after_days)
    for j in r.jobs:
        j.last_seen = stamp
        if "&" in j.title:
            j.title = html.unescape(j.title)
        if "&" in j.company:
            j.company = html.unescape(j.company)
        if c.ats != Ats.FEED.value:
            j.company = c.name or j.company
        index[j.id] = spill.tell()
        spill.write(dumps(j).encode("utf-8"))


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


def merge(prev_path: Path, spill_path: Path, index: dict[str, int], ok_boards: set[tuple[str, str]], stamp: str,
          keep: Callable[[Job], bool], gone: Callable[[Job], None] | None = None) -> tuple[int, int]:
    """Rewrite `prev_path` line by line: jobs of successfully read boards are replaced by the fresh fetch
    (spilled, found through `index`), all other jobs are kept unless `keep` says no. Feed boards are the
    exception: their absent jobs are kept too and left to the feed expiry in `keep`. Both inputs are sorted
    by id, so the output is too. Returns (live, closed)."""
    fresh_ids = sorted(index)
    live = closed = 0
    k = 0
    tmp = prev_path.with_suffix(prev_path.suffix + ".tmp")

    def put_fresh(out, spill, fid: str, old: dict | None) -> None:
        nonlocal live, closed
        spill.seek(index[fid])
        d = json.loads(spill.readline())
        d["first_seen"] = (old or {}).get("first_seen") or stamp
        # SmartRecruiters lists carry no text: reuse yesterday's (an S0 drop is minimal and has no description key)
        if (old and d["ats"] == Ats.SMARTRECRUITERS.value and "description" in d and not d["description"]
                and old.get("description")):
            d["description"] = old["description"]
        if not keep(minimal(d)):
            closed += 1
            if old and gone:
                gone(minimal(old))
            return
        out.write(json.dumps(d, ensure_ascii=False, sort_keys=True) + "\n")
        live += 1

    with open(spill_path, "rb") as spill, open(tmp, "w", encoding="utf-8") as out:
        last = ""
        if prev_path.exists():
            with open(prev_path, encoding="utf-8") as prev:
                for line in prev:
                    if not line.strip():
                        continue
                    d = json.loads(line)
                    pid = d["id"]
                    if pid <= last:
                        if pid == last:
                            continue
                        raise ValueError(f"{prev_path} is not sorted by id at {pid}")
                    last = pid
                    while k < len(fresh_ids) and fresh_ids[k] < pid:
                        put_fresh(out, spill, fresh_ids[k], None)
                        k += 1
                    if k < len(fresh_ids) and fresh_ids[k] == pid:
                        put_fresh(out, spill, pid, d)
                        k += 1
                        continue
                    m = minimal(d)
                    if ((d["ats"], d["board"].lower()) in ok_boards and d["ats"] != Ats.FEED.value) or not keep(m):
                        closed += 1   # absent from a successful read, expired or unconfirmed
                        if gone:
                            gone(m)
                        continue
                    out.write(line if line.endswith("\n") else line + "\n")
                    live += 1
        for fid in fresh_ids[k:]:
            put_fresh(out, spill, fid, None)
    os.replace(tmp, prev_path)
    return live, closed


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
