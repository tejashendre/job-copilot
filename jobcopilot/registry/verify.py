"""Live verification of a board: a board is written to the registry only if its API answers."""

from __future__ import annotations

import threading
from collections import defaultdict
from functools import partial

import httpx

from jobcopilot.collect.ats import ADAPTERS, workday
from jobcopilot.collect.common import TIMEOUT, BoardError
from jobcopilot.models import Job

HOST_LIMIT = 4  # concurrent requests per ATS host: polite by default
_sems: dict[str, threading.Semaphore] = defaultdict(lambda: threading.Semaphore(HOST_LIMIT))
_lock = threading.Lock()
# Liveness only needs the first page: a big Workday board is up to 100 requests when read whole.
PROBES = {"workday": partial(workday.fetch, max_pages=1)}


def make_client() -> httpx.Client:
    return httpx.Client(timeout=TIMEOUT, follow_redirects=True,
                        limits=httpx.Limits(max_connections=32, max_keepalive_connections=16))


def board_jobs(ats: str, board: str, client: httpx.Client) -> list[Job]:
    """The board's jobs under the per-host limit; raises BoardError when the board does not answer."""
    with _lock:
        sem = _sems[ats]
    with sem:
        return PROBES.get(ats, ADAPTERS[ats])(board, client=client)


def board_job_count(ats: str, board: str, client: httpx.Client) -> int | None:
    """Number of jobs when the board answers, None when it does not (404, 429, timeout, bad payload).
    A failed read is never an empty board."""
    try:
        return len(board_jobs(ats, board, client))
    except BoardError:
        return None
