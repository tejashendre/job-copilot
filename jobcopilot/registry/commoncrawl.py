"""Common Crawl discovery: list ATS board tokens seen in the crawl, verify each live, add to the registry.

The CDX index is read from its shards on data.commoncrawl.org: `cluster.idx` (one line per block of
about 3,000 sorted SURT keys) is bisected with HTTP range requests, then only the blocks under each ATS
host prefix are downloaded (each block is an independent gzip member). This is the same index the
index.commoncrawl.org server answers from, read the way Common Crawl recommends for bulk use; that
server is heavily rate-limited and resets connections from some networks.

Resumable: blocks already read, tokens found and boards already checked are kept in a state file, so
an interrupted run continues where it stopped. Requests are sequential and paced.
"""

from __future__ import annotations

import gzip
import json
import logging
import re
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor, TimeoutError, as_completed
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from jobcopilot.collect.common import USER_AGENT, BoardError
from jobcopilot.models import Company
from jobcopilot.registry.verify import board_jobs

log = logging.getLogger("jobcopilot.registry")

DATA_URL = "https://data.commoncrawl.org/"
CRAWLS_URL = DATA_URL + "cc-index/collections/index.html"  # newest crawl first
STATE_PATH = Path(__file__).resolve().parents[2] / ".cache" / "commoncrawl" / "state.json"
PAUSE = 1.0          # seconds between requests to data.commoncrawl.org (at most 1 request per second)
RETRIES = 5
CHUNK = 16384        # bytes read per probe of cluster.idx
WORKERS = 24
BATCH = 200
BATCH_DEADLINE = 300
BREAKER = 20         # consecutive transient failures on one ATS host stop its verification for this run
INDEX_BREAKER = 3    # consecutive unreadable index reads stop harvesting the rest of that crawl for this run


@dataclass(frozen=True)
class Pattern:
    ats: str
    host: str        # "jobs.lever.co" (path token) or "*.recruitee.com" (subdomain token)

    @property
    def subdomain(self) -> bool:
        return self.host.startswith("*.")

    @property
    def surt(self) -> str:
        """SURT key prefix: jobs.lever.co -> "co,lever,jobs)/", *.recruitee.com -> "com,recruitee,"."""
        labels = self.host.removeprefix("*.").split(".")[::-1]
        return ",".join(labels) + ("," if self.subdomain else ")/")


PATTERNS = [
    Pattern("greenhouse", "job-boards.greenhouse.io"),
    Pattern("greenhouse", "boards.greenhouse.io"),
    Pattern("lever", "jobs.lever.co"),
    Pattern("ashby", "jobs.ashbyhq.com"),
    Pattern("workable", "apply.workable.com"),
    Pattern("smartrecruiters", "jobs.smartrecruiters.com"),
    Pattern("recruitee", "*.recruitee.com"),
    Pattern("personio", "*.jobs.personio.de"),
    Pattern("personio", "*.jobs.personio.com"),
    Pattern("teamtailor", "*.teamtailor.com"),
    Pattern("workday", "*.myworkdayjobs.com"),   # token "tenant.wd5/Site": subdomain plus first path segment
    Pattern("bamboohr", "*.bamboohr.com"),
    Pattern("breezy", "*.breezy.hr"),
    Pattern("pinpoint", "*.pinpointhq.com"),
    Pattern("rippling", "ats.rippling.com"),
]

# Path segments and subdomains that belong to the ATS itself, not to an employer board.
_NOT_A_TOKEN = {
    "api", "app", "apps", "assets", "blog", "career", "careers", "cdn", "docs", "embed", "favicon.ico",
    "help", "j", "jobs", "login", "mail", "oneclick-ui", "robots.txt", "signin", "sitemap.xml",
    "static", "status", "support", "widget", "www",
}
_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,79}$")
_WORKDAY_HOST_RE = re.compile(r"^[a-z0-9][a-z0-9-]*\.wd\d{1,3}$")
# Workday site names are often generic ("Careers", "External"), so only its own paths are excluded.
_WORKDAY_NOT_A_SITE = {"wday", "job", "login", "signin", "robots.txt", "favicon.ico", "sitemap.xml"}
_LOCALE_RE = re.compile(r"^[a-z]{2}-[A-Za-z]{2}$")   # "en-US" before the site name in some links


def _workday_token(sub: str, path: str) -> str:
    if not _WORKDAY_HOST_RE.match(sub):
        return ""
    segments = [unquote(s) for s in path.split("/") if s]
    if segments and _LOCALE_RE.match(segments[0]):
        segments = segments[1:]
    site = segments[0] if segments else ""
    if not site or site.lower() in _WORKDAY_NOT_A_SITE or not _TOKEN_RE.match(site):
        return ""
    return f"{sub}/{site}"


def extract_token(pattern: Pattern, url: str) -> str:
    """Board token from a crawled URL on the pattern's host, or "" when the URL names no board."""
    parsed = urlparse(url if "//" in url else f"//{url}")
    host = (parsed.hostname or "").lower()
    if pattern.subdomain:
        suffix = pattern.host[1:]  # ".recruitee.com"
        token = host[: -len(suffix)] if host.endswith(suffix) else ""
        if pattern.ats == "workday":
            return _workday_token(token, parsed.path)
    else:
        if host != pattern.host:
            return ""
        segments = [s for s in parsed.path.split("/") if s]
        token = unquote(segments[0]) if segments else ""
        if token == "embed":  # boards.greenhouse.io/embed/job_board?for=<token>
            token = (parse_qs(parsed.query).get("for") or [""])[0]
    token = token.strip()
    if token.lower() in _NOT_A_TOKEN or not _TOKEN_RE.match(token):
        return ""
    return token


class CrawlIndexError(Exception):
    """A crawl index read failed after retries (or returned a corrupt block): harvest skips that block or
    host, and the next run tries it again."""


def request(client: httpx.Client, method: str, url: str, headers: dict | None = None,
            pause: float | None = None) -> httpx.Response:
    """One request with a pause before it and exponential backoff on throttling (403, 429, 5xx) and
    network errors. Raises CrawlIndexError when it never succeeds."""
    headers = {"User-Agent": USER_AGENT, **(headers or {})}
    pause = PAUSE if pause is None else pause
    for attempt in range(RETRIES):
        time.sleep(pause * 4 ** attempt)
        try:
            resp = client.request(method, url, headers=headers)
        except httpx.HTTPError as exc:
            log.warning("commoncrawl %s: %s (attempt %d)", url, type(exc).__name__, attempt + 1)
            continue
        if resp.status_code in (200, 206):
            return resp
        # Common Crawl throttles with S3 "503 SlowDown" and with a CloudFront 403 page: the data is public,
        # so a 403 here means "slow down" too.
        if resp.status_code not in (403, 429, 500, 502, 503, 504):
            break
        log.warning("commoncrawl %s: HTTP %d (attempt %d)", url, resp.status_code, attempt + 1)
    raise CrawlIndexError(f"could not read {url}")


def fetch_bytes(client: httpx.Client, url: str, start: int | None = None, end: int | None = None,
                pause: float | None = None) -> bytes:
    headers = {"Range": f"bytes={start}-{end}"} if start is not None else None
    return request(client, "GET", url, headers, pause).content


class CrawlIndex:
    """Range reads on one crawl's CDX shards."""

    def __init__(self, crawl: str, client: httpx.Client, pause: float | None = None) -> None:
        self.crawl = crawl
        self.client = client
        self.pause = pause
        self.base = f"{DATA_URL}cc-index/collections/{crawl}/indexes/"
        self._size: int | None = None

    def _get(self, name: str, start: int | None = None, end: int | None = None) -> bytes:
        return fetch_bytes(self.client, self.base + name, start, end, self.pause)

    def size(self) -> int:
        if self._size is None:
            # A 1-byte range rather than HEAD: the same GET path as every other read, retried the same way.
            resp = request(self.client, "GET", self.base + "cluster.idx", {"Range": "bytes=0-0"}, self.pause)
            total = resp.headers.get("content-range", "").rpartition("/")[2]
            self._size = int(total) if total.isdigit() else len(resp.content)
        return self._size

    def _first_key_after(self, offset: int) -> str:
        """Key of the first cluster.idx line that starts after `offset` (or at 0). "\uffff" past the end."""
        data = self._get("cluster.idx", offset, offset + CHUNK - 1)
        if offset:
            nl = data.find(b"\n")
            data = data[nl + 1:] if nl >= 0 else b""
        line = data.split(b"\n", 1)[0]
        return line.decode("utf-8", "replace").split("\t", 1)[0].split(" ", 1)[0] if line else "\uffff"

    def blocks(self, prefix: str) -> list[tuple[str, int, int]]:
        """(shard, offset, length) of every block that may hold keys starting with `prefix`: the last
        block whose first key sorts before the prefix, then every block whose first key starts with it."""
        lo, hi = 0, self.size()
        while hi - lo > 4 * CHUNK:
            mid = (lo + hi) // 2
            if self._first_key_after(mid) < prefix:
                lo = mid
            else:
                hi = mid
        out: list[tuple[str, int, int]] = []
        prev: tuple[str, int, int] | None = None
        pos, buf, skip_partial = lo, b"", lo > 0
        while True:
            chunk = self._get("cluster.idx", pos, pos + 4 * CHUNK - 1)
            pos += len(chunk)
            buf += chunk
            lines = buf.split(b"\n")
            buf = lines.pop()
            end = not chunk or pos >= self.size()
            if end and buf:
                lines.append(buf)
            if skip_partial and lines:
                lines.pop(0)  # the line `lo` fell inside started before it
                skip_partial = False
            for raw in lines:
                parts = raw.decode("utf-8", "replace").split("\t")
                if len(parts) < 4:
                    continue
                key = parts[0].split(" ", 1)[0]
                block = (parts[1], int(parts[2]), int(parts[3]))
                if key < prefix:
                    prev = block
                elif key.startswith(prefix):
                    if prev:
                        out.append(prev)
                        prev = None
                    out.append(block)
                else:
                    if prev:
                        out.append(prev)
                    return out
            if end:
                if prev:
                    out.append(prev)
                return out

    def urls(self, block: tuple[str, int, int], prefix: str) -> list[str]:
        shard, offset, length = block
        try:
            raw = gzip.decompress(self._get(shard, offset, offset + length - 1))
        except (OSError, EOFError, zlib.error) as exc:  # gzip.BadGzipFile is an OSError
            raise CrawlIndexError(f"corrupt block {shard}:{offset} ({type(exc).__name__})") from exc
        out = []
        for line in raw.decode("utf-8", "replace").splitlines():
            if not line.startswith(prefix):
                continue
            try:
                out.append(json.loads(line.split(" ", 2)[2])["url"])
            except (IndexError, KeyError, ValueError):
                continue
        return out


def latest_crawls(client: httpx.Client, n: int) -> list[str]:
    """IDs of the `n` newest crawls that have a CDX index, newest first."""
    text = fetch_bytes(client, CRAWLS_URL).decode("utf-8", "replace")
    ids = list(dict.fromkeys(re.findall(r"CC-MAIN-\d{4}-\d{2}", text)))
    if not ids:
        raise CrawlIndexError("no crawl IDs in the Common Crawl index listing")
    return ids[:n]


# State: {"blocks": {"<crawl>|<host>": ["shard:offset", ...]}, "tokens": {ats: [token, ...]},
#         "checked": {slug: "ok" | "empty" | "gone"}}. Transient failures are not recorded: retried next run.
def load_state(path: Path) -> dict:
    if path.exists():
        state = json.loads(path.read_text(encoding="utf-8"))
    else:
        state = {}
    for k in ("blocks", "tokens", "checked"):
        state.setdefault(k, {})
    return state


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=0, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def harvest(index: CrawlIndex, patterns: list[Pattern], state: dict, path: Path,
            max_blocks: int | None = None) -> dict:
    """Read every unread block under each pattern and add its tokens to `state["tokens"]`.

    An index read that fails after retries does not stop the run: the block (or the host's whole block
    listing) is skipped, logged and counted, and is not marked read, so the next run tries it again.
    After INDEX_BREAKER failures in a row the rest of this crawl is left for the next run, so a throttling
    Common Crawl is not asked again and again. Returns {"blocks_skipped", "hosts_skipped", "stopped"}."""
    out = {"blocks_skipped": 0, "hosts_skipped": 0, "stopped": False}
    streak = 0
    for p in patterns:
        if streak >= INDEX_BREAKER:
            out["stopped"] = True
            log.warning("commoncrawl %s: %d index reads failed in a row; rest of this crawl left for the next run",
                        index.crawl, streak)
            break
        key = f"{index.crawl}|{p.host}"
        done = set(state["blocks"].setdefault(key, []))
        tokens = {t.lower(): t for t in state["tokens"].setdefault(p.ats, [])}
        try:
            blocks = index.blocks(p.surt)
        except CrawlIndexError as exc:
            out["hosts_skipped"] += 1
            streak += 1
            log.warning("commoncrawl %s %s: block list unreadable, host skipped (%s)", index.crawl, p.host, exc)
            continue
        todo = [b for b in blocks if f"{b[0]}:{b[1]}" not in done]
        if max_blocks is not None:
            todo = todo[:max_blocks]
        log.info("commoncrawl %s %s: %d blocks, %d to read", index.crawl, p.host, len(blocks), len(todo))
        for b in todo:
            if streak >= INDEX_BREAKER:
                out["stopped"] = True
                log.warning("commoncrawl %s: %d index reads failed in a row; rest of this crawl left for the "
                            "next run", index.crawl, streak)
                break
            try:
                urls = index.urls(b, p.surt)
            except CrawlIndexError as exc:
                out["blocks_skipped"] += 1
                streak += 1
                log.warning("commoncrawl %s %s: block %s:%d unreadable, skipped (%s)",
                            index.crawl, p.host, b[0], b[1], exc)
                continue
            streak = 0
            for url in urls:
                t = extract_token(p, url)
                if t:
                    tokens.setdefault(t.lower(), t)
            state["blocks"][key].append(f"{b[0]}:{b[1]}")
            state["tokens"][p.ats] = sorted(tokens.values(), key=str.lower)
            save_state(path, state)
        log.info("commoncrawl %s: %d tokens so far", p.ats, len(tokens))
    return out


def check(ats: str, token: str, client: httpx.Client) -> tuple[str, Company | None]:
    """("ok", company) for a board answering with jobs; "empty" for a board answering with none (not added:
    a crawled token can be a long-dead board); "gone" for a definitive failure; "retry" for a transient one."""
    try:
        jobs = board_jobs(ats, token, client)
    except BoardError as exc:
        return ("retry" if exc.retryable else "gone"), None
    if not jobs:
        return "empty", None
    name = jobs[0].company if jobs[0].company and jobs[0].company != token else token
    return "ok", Company(slug=f"{ats}:{token.lower()}", name=name, ats=ats, board=token, tier=2,
                         found_via="commoncrawl", last_job_count=len(jobs))


def candidates(state: dict, known: set[str], ats_filter: set[str] | None = None) -> list[tuple[str, str]]:
    """(ats, token) pairs not in the registry and not yet checked."""
    out = []
    for ats, tokens in sorted(state["tokens"].items()):
        if ats_filter and ats not in ats_filter:
            continue
        for t in tokens:
            slug = f"{ats}:{t.lower()}"
            if slug not in known and slug not in state["checked"]:
                out.append((ats, t))
    return out


def verify(todo: list[tuple[str, str]], client: httpx.Client, state: dict, path: Path,
           on_batch=None) -> tuple[list[Company], dict[str, int]]:
    """Verify candidates live in batches (per-host limits come from registry.verify). Interleaves ATS so
    every host works in parallel. A host that fails transiently BREAKER times in a row (for example
    HTTP 429) is not asked again this run; its tokens stay candidates. `on_batch(found_so_far)` lets
    the caller save the registry."""
    by_ats: dict[str, list[tuple[str, str]]] = {}
    for item in todo:
        by_ats.setdefault(item[0], []).append(item)
    order = [x for group in zip_longest_all(list(by_ats.values())) for x in group]
    found: list[Company] = []
    tally = {"ok": 0, "empty": 0, "gone": 0, "retry": 0}
    streak: dict[str, int] = {}
    lock = threading.Lock()

    def guarded(ats: str, token: str) -> tuple[str, Company | None]:
        with lock:
            if streak.get(ats, 0) >= BREAKER:
                return "retry", None
        verdict, company = check(ats, token, client)
        with lock:
            streak[ats] = streak.get(ats, 0) + 1 if verdict == "retry" else 0
            if streak[ats] == BREAKER:
                log.warning("commoncrawl verify: %s failed %d times in a row, skipped for this run", ats, BREAKER)
        return verdict, company

    for i in range(0, len(order), BATCH):
        pool = ThreadPoolExecutor(max_workers=WORKERS)
        futures = {pool.submit(guarded, ats, t): (ats, t) for ats, t in order[i:i + BATCH]}
        try:
            for fut in as_completed(futures, timeout=BATCH_DEADLINE):
                ats, t = futures[fut]
                verdict, company = fut.result()
                tally[verdict] += 1
                if verdict != "retry":
                    state["checked"][f"{ats}:{t.lower()}"] = verdict
                if company:
                    found.append(company)
        except TimeoutError:
            log.warning("commoncrawl verify batch %d stalled past %ds: rest retried next run",
                        i // BATCH, BATCH_DEADLINE)
        pool.shutdown(wait=False, cancel_futures=True)
        save_state(path, state)
        log.info("commoncrawl verify: %d/%d checked, %s", min(i + BATCH, len(order)), len(order), tally)
        if on_batch:
            on_batch(found)
    return found, tally


def zip_longest_all(groups: list[list]) -> list[list]:
    """Round-robin rows: [[a1, b1], [a2, b2], [a3]]."""
    rows = []
    for i in range(max((len(g) for g in groups), default=0)):
        rows.append([g[i] for g in groups if i < len(g)])
    return rows


def run(registry_path: Path, *, crawls: int = 6, crawl_ids: list[str] | None = None,
        ats: set[str] | None = None, state_path: Path = STATE_PATH, max_blocks: int | None = None,
        verify_limit: int | None = None, client: httpx.Client | None = None) -> dict:
    """Harvest tokens from the newest `crawls` crawls, verify the new ones, merge into the registry.
    Returns the numbers the CLI prints and the audit log records."""
    from jobcopilot.registry.build import merge
    from jobcopilot.registry.store import read_companies, write_companies
    from jobcopilot.registry.verify import make_client

    own = client is None
    client = client or make_client()
    try:
        state = load_state(state_path)
        patterns = [p for p in PATTERNS if not ats or p.ats in ats]
        ids = crawl_ids or latest_crawls(client, crawls)
        skipped = {"blocks": 0, "hosts": 0, "crawls_stopped": 0}
        for crawl in ids:
            h = harvest(CrawlIndex(crawl, client), patterns, state, state_path, max_blocks)
            skipped["blocks"] += h["blocks_skipped"]
            skipped["hosts"] += h["hosts_skipped"]
            skipped["crawls_stopped"] += h["stopped"]
        base = read_companies(registry_path)
        before = len(base)
        todo = candidates(state, {c.slug for c in base}, ats)
        if verify_limit is not None:
            todo = todo[:verify_limit]
        log.info("commoncrawl: %d new tokens to verify", len(todo))
        found, tally = verify(todo, client, state, state_path,
                              on_batch=lambda f: write_companies(registry_path, merge(base, f)))
        merged = merge(base, found)
        write_companies(registry_path, merged)
    finally:
        if own:
            client.close()
    tokens = {a: len(t) for a, t in sorted(state["tokens"].items()) if not ats or a in ats}
    added: dict[str, int] = {}
    for c in found:
        added[c.ats] = added.get(c.ats, 0) + 1
    return {"crawls": ids, "tokens": tokens, "candidates": len(todo), "verdicts": tally,
            "added": dict(sorted(added.items())), "skipped": skipped, "registry_before": before, "registry_after": len(merged),
            "companies": merged}


def format_report(r: dict) -> str:
    from jobcopilot.registry.build import format_counts

    lines = [f"commoncrawl: crawls {', '.join(r['crawls'])}"]
    lines += [f"  tokens {k}: {v}" for k, v in r["tokens"].items()]
    sk = r.get("skipped") or {}
    if any(sk.values()):
        lines.append(f"  index unreadable: {sk['blocks']} blocks and {sk['hosts']} host lists skipped, "
                     f"{sk['crawls_stopped']} crawls stopped early (all retried next run)")
    v = r["verdicts"]
    lines.append(f"  verified {r['candidates']} new tokens: {v['ok']} live with jobs, {v['empty']} empty, "
                 f"{v['gone']} gone, {v['retry']} failed transiently (retried next run)")
    lines += [f"  added {k}: {n}" for k, n in r["added"].items()]
    lines.append(f"  registry {r['registry_before']} -> {r['registry_after']} boards")
    return "\n".join(lines) + "\n" + format_counts(r["companies"])
