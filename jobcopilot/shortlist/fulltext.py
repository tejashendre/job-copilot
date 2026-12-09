"""Full posting text for the jobs in the apply queue (slice Q.3), read from the employer's own job board.

The published file (data/site_jobs.jsonl) keeps 1,500 characters of a posting and the working file 2,000, so a
chat assistant tailoring from the queue saw only the start of most postings (9 Dec 2026: 537 of the 540 jobs
with a file were cut). Here each listed job is read again, once, from its board's public API:

  greenhouse        one job:   boards-api.greenhouse.io/v1/boards/{board}/jobs/{id}
  lever             one job:   api.lever.co/v0/postings/{board}/{id}
  ashby, recruitee  the board once per run, then the job by id
  smartrecruiters, workday, bamboohr, rippling: enrich/descriptions.refetch_description (its 6,000 characters)

A board that answers 404 or 410 for the job, or a board read whole that no longer lists it, means the job is
closed: it is remembered as {"id", "text": "", "closed": date} and the apply queue leaves it out (slice Q.4).
Other boards keep the published text, and the job's file says it was cut. Results are kept in
data/job_texts.jsonl ({"id", "text", "read"}, or {"id", "text": "", "failed": date} for a job whose read failed,
tried again on a later day), so a posting is read once; entries for jobs no longer listed are
dropped on save. A run stops after `budget` seconds or REFETCH_STOP_AFTER failures in a row; the rest wait for
the next run. Nothing personal is sent: only the public job board URLs are requested.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Callable

import httpx

from jobcopilot.collect.common import BoardError, get_json, html_to_text

TEXT_LIMIT = 12000          # characters kept per posting
DEFAULT_BUDGET = 240        # seconds of fetching per run
STOP_AFTER = 5              # failures in a row before the run stops fetching
TIMEOUT = 20

GREENHOUSE_JOB = "https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{id}"
LEVER_JOB = "https://api.lever.co/v0/postings/{board}/{id}"
ASHBY_BOARD = "https://api.ashbyhq.com/posting-api/job-board/{board}"
RECRUITEE_BOARD = "https://{board}.recruitee.com/api/offers/"
REFETCH = frozenset({"smartrecruiters", "workday", "bamboohr", "rippling"})
SUPPORTED = frozenset({"greenhouse", "lever", "ashby", "recruitee"}) | REFETCH


def _text(raw: str, *, unescape_first: bool = False) -> str:
    return html_to_text(raw or "", unescape_first=unescape_first, limit=TEXT_LIMIT)


def greenhouse_text(payload: dict) -> str:
    if not isinstance(payload, dict) or "content" not in payload:
        raise BoardError("greenhouse: no content in the job")
    return _text(payload["content"], unescape_first=True)


def lever_text(payload: dict) -> str:
    """Description, then each list (requirements, responsibilities) with its heading, then the closing text."""
    if not isinstance(payload, dict):
        raise BoardError("lever: unexpected payload shape")
    parts = [payload.get("descriptionPlain") or _text(payload.get("description", ""))]
    for lst in payload.get("lists") or []:
        body = _text(lst.get("content", ""))
        if body:
            parts.append(f"{(lst.get('text') or '').strip()}\n{body}".strip())
    parts.append(payload.get("additionalPlain") or _text(payload.get("additional", "")))
    return "\n\n".join(p.strip() for p in parts if p and p.strip())[:TEXT_LIMIT]


def ashby_texts(payload: dict) -> dict[str, str]:
    if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
        raise BoardError("ashby: unexpected payload shape")
    return {str(j.get("id")): (j.get("descriptionPlain") or _text(j.get("descriptionHtml", "")))[:TEXT_LIMIT]
            for j in payload["jobs"] if isinstance(j, dict)}


def recruitee_texts(payload: dict) -> dict[str, str]:
    if not isinstance(payload, dict) or not isinstance(payload.get("offers"), list):
        raise BoardError("recruitee: unexpected payload shape")
    return {str(j.get("id")): "\n\n".join(x for x in (_text(j.get("description", "")),
                                                      _text(j.get("requirements", ""))) if x)[:TEXT_LIMIT]
            for j in payload["offers"] if isinstance(j, dict)}


class Closed(BoardError):
    """The employer's board says the job is gone."""


def _closed_status(exc: BoardError) -> bool:
    return str(exc).startswith(("HTTP 404 ", "HTTP 410 "))


class Reader:
    """Reads postings for one run; boards read once are kept for the run."""

    def __init__(self, client: httpx.Client | None = None):
        self.client = client
        self.boards: dict[tuple[str, str], dict[str, str]] = {}

    def text(self, job: dict) -> str:
        """The posting text of a site_jobs.jsonl job, or "" when its board is not supported. Raises Closed when
        the board says the job is gone, BoardError on any other failure."""
        try:
            return self._text(job)
        except Closed:
            raise
        except BoardError as exc:
            if _closed_status(exc):
                raise Closed(str(exc)) from exc
            raise

    def _text(self, job: dict) -> str:
        ats, board, ext = job.get("ats", ""), job.get("board", ""), str(job.get("external_id", ""))
        if not board or not ext:
            return ""
        if ats == "greenhouse":
            return greenhouse_text(get_json(GREENHOUSE_JOB.format(board=board, id=ext), client=self.client))
        if ats == "lever":
            return lever_text(get_json(LEVER_JOB.format(board=board, id=ext), client=self.client))
        if ats in ("ashby", "recruitee"):
            key = (ats, board)
            if key not in self.boards:
                if ats == "ashby":
                    self.boards[key] = ashby_texts(get_json(ASHBY_BOARD.format(board=board), client=self.client))
                else:
                    self.boards[key] = recruitee_texts(get_json(RECRUITEE_BOARD.format(board=board), client=self.client))
            if ext not in self.boards[key]:
                raise Closed(f"{ats}:{board} no longer lists job {ext}")
            return self.boards[key][ext]
        if ats in REFETCH:
            from jobcopilot.enrich.descriptions import refetch_description
            from jobcopilot.models import Job

            return refetch_description(Job.from_dict({**job, "description": ""}), self.client)
        return ""


def load(path: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    row = json.loads(line)
                    if row.get("id") and (row.get("text") or row.get("failed") or row.get("closed")):
                        out[row["id"]] = row
    except (OSError, ValueError):
        return {}
    return out


def save(path: Path, cache: dict[str, dict], keep: set[str]) -> int:
    rows = [cache[i] for i in sorted(keep) if i in cache]
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    tmp.replace(path)
    return len(rows)


def fill(jobs: list[dict], path: Path, *, today: str, fetch: Callable[[dict], str] | None = None,
         budget: float = DEFAULT_BUDGET, clock: Callable[[], float] = time.monotonic,
         keep_closed: set[str] | None = None) -> dict:
    """Reads the posting of each job in `jobs` not yet in the cache file at `path`, then saves the cache with
    these jobs, plus the closed marks of `keep_closed` (jobs still published). `fetch(job) -> text` (tests); by default a Reader over one httpx client.
    Returns {"cached", "read", "failed", "closed", "unsupported", "left", "texts": {id: text}, "closed_ids": set}."""
    cache = load(path)
    out = {"cached": 0, "read": 0, "failed": 0, "closed": 0, "unsupported": 0, "left": 0}
    client = None
    if fetch is None:
        client = httpx.Client(timeout=TIMEOUT, follow_redirects=True)
        fetch = Reader(client).text
    start, misses, stopped = clock(), 0, False
    try:
        for j in jobs:
            jid = j.get("id", "")
            row = cache.get(jid) or {}
            if row.get("text"):
                out["cached"] += 1
                continue
            if row.get("closed"):
                out["closed"] += 1
                continue
            if row.get("failed") == today:
                out["failed"] += 1
                continue
            if j.get("ats") not in SUPPORTED:
                out["unsupported"] += 1
                continue
            if stopped or clock() - start > budget:
                stopped = True
                out["left"] += 1
                continue
            try:
                text = (fetch(j) or "").strip()
            except Closed:
                cache[jid] = {"id": jid, "text": "", "closed": today}
                out["closed"] += 1
                misses = 0
                continue
            except (BoardError, httpx.HTTPError, ValueError, KeyError, TypeError):
                text = ""
            if text:
                cache[jid] = {"id": jid, "text": text[:TEXT_LIMIT], "read": today}
                out["read"] += 1
                misses = 0
            else:
                cache[jid] = {"id": jid, "text": "", "failed": today}
                out["failed"] += 1
                misses += 1
                stopped = misses >= STOP_AFTER
    finally:
        if client is not None:
            client.close()
    keep = {j.get("id", "") for j in jobs} | {i for i in keep_closed or () if (cache.get(i) or {}).get("closed")}
    save(path, cache, keep)
    out["texts"] = {i: r["text"] for i, r in cache.items() if r.get("text")}
    out["closed_ids"] = {i for i, r in cache.items() if r.get("closed")}
    return out
