"""Workday career sites (myworkdayjobs.com), read through the public JSON endpoints the site's own job
search calls. No login. Observed from the page's network calls on 3 Nov 2026 (NVIDIA's public site):

    POST https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs
         {"appliedFacets": {}, "limit": 20, "offset": N, "searchText": ""}
         -> {"total": n (first page only; later pages say 0), "jobPostings": [{title, externalPath,
             locationsText, postedOn ("Posted Today", "Posted 3 Days Ago", "Posted 30+ Days Ago"), ...}]}
    GET  https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}{externalPath}
         -> {"jobPostingInfo": {jobDescription (HTML), location, country {descriptor}, startDate, ...}}

The list carries no description, so Workday jobs are treated like SmartRecruiters ones: the text is
fetched later, only for jobs that pass S0 (enrich/descriptions.py). Board token: "{tenant}.{wd}/{site}",
for example "nvidia.wd5/NVIDIAExternalCareerSite". External id: the posting's externalPath.

Limit: Workday reports at most 2,000 jobs per search, so a board above that is read up to 2,000.
"""

from __future__ import annotations

import re
import threading
import time
from datetime import UTC, date, datetime, timedelta

import httpx

from jobcopilot.collect.common import (
    TIMEOUT,
    USER_AGENT,
    BoardError,
    country_iso,
    remote_kind,
)
from jobcopilot.enrich.location import location_to_country
from jobcopilot.models import Ats, Job, job_id

PAGE = 20            # the site's own page size; larger values are refused by some tenants
MAX_PAGES = 100      # 2,000 jobs: Workday's own ceiling for one search
PAUSE = 0.3          # seconds between pages of one board
# A page answered HTTP 429 is asked again in place, so the pages already read are kept (19 Nov run: 351
# boards failed on 429, each retried from page 0 by the runner after 2 s and 4 s). The wait is the
# server's Retry-After when it sends seconds, else these; both are capped. Engineering starting values.
PAGE_RETRY_WAITS = (5.0, 15.0)
RETRY_AFTER_CAP = 60.0
SLEEP = time.sleep
_BOARD_RE = re.compile(r"^([a-z0-9][a-z0-9-]*)\.(wd\d{1,3})/([A-Za-z0-9_-]+)$", re.IGNORECASE)
_POSTED_RE = re.compile(r"(\d+)\+?\s+days?\s+ago", re.IGNORECASE)


def parse_board(board: str) -> tuple[str, str, str]:
    m = _BOARD_RE.match(board.strip())
    if not m:
        raise BoardError(f"workday: board must look like tenant.wd5/Site, got {board!r}")
    return m.group(1).lower(), m.group(2).lower(), m.group(3)


def base_url(board: str) -> str:
    tenant, wd, site = parse_board(board)
    return f"https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}"


def public_url(board: str, external_path: str) -> str:
    tenant, wd, site = parse_board(board)
    return f"https://{tenant}.{wd}.myworkdayjobs.com/{site}{external_path}"


def posted_date(text: str, today: date) -> str:
    """"Posted Today" -> today; "Posted Yesterday" -> today - 1; "Posted 30+ Days Ago" -> today - 30."""
    t = (text or "").lower()
    if "today" in t:
        return today.isoformat()
    if "yesterday" in t:
        return (today - timedelta(days=1)).isoformat()
    m = _POSTED_RE.search(t)
    return (today - timedelta(days=int(m.group(1)))).isoformat() if m else ""


def location_country(location: str, external_path: str = "") -> str:
    """Workday writes locations country first ("Netherlands, Remote", "US, CA, Santa Clara"). "2 Locations"
    names none: then the first segment of the posting path ("/job/Netherlands-Remote/...") is tried."""
    parts = [p.strip() for p in (location or "").split(",") if p.strip()]
    code = country_iso(parts[0]) if parts else ""
    if code:
        return code
    # "City, XX": XX is often a US state or Canadian province ("Lafayette, IN", "Montgomery, AL"), not a
    # country (India, Albania). The shared parser knows which; a bare last code would mislabel the job.
    code = location_to_country(location) if len(parts) >= 2 else ""
    if code:
        return code
    segs = [s for s in external_path.split("/") if s]
    if len(segs) >= 2 and segs[0] == "job":
        words = segs[1].split("-")
        for n in range(len(words), 0, -1):   # longest prefix first: "United-Kingdom-London" -> "United Kingdom"
            code = country_iso(" ".join(words[:n]))
            if code:
                return code
    return ""


def retry_after(resp: httpx.Response, default: float) -> float:
    """Seconds to wait from a Retry-After header given in seconds, capped; `default` otherwise."""
    try:
        wait = float(resp.headers.get("Retry-After", ""))
    except ValueError:
        return default
    return min(max(wait, 0.0), RETRY_AFTER_CAP)


class CollectionDeferred(BoardError):
    """The Workday share of the collection window is over."""


class RequestPacer:
    """One Workday request stream per collector stage, shared by all its workers."""

    def __init__(self, clock=time.monotonic, sleep=time.sleep, budget_seconds=None):
        self.clock = clock
        self.sleep = sleep
        self.lock = threading.Lock()
        self.next_start = 0.0
        self.deadline = None if budget_seconds is None else clock() + budget_seconds

    def hooks(self) -> dict:
        return {"request": [self.before], "response": [self.after]}

    def before(self, request: httpx.Request) -> None:
        if not request.url.host.endswith(".myworkdayjobs.com"):
            return
        while True:
            with self.lock:
                now = self.clock()
                if self.deadline is not None and max(now, self.next_start) >= self.deadline:
                    raise CollectionDeferred("Workday collection time budget reached")
                delay = self.next_start - now
                if delay <= 0:
                    self.next_start = now + 1.0
                    return
            # A different worker can extend the cooldown while we sleep.
            self.sleep(delay)

    def after(self, response: httpx.Response) -> None:
        if response.status_code == 429 and response.request.url.host.endswith(".myworkdayjobs.com"):
            delay = retry_after(response, PAGE_RETRY_WAITS[0])
            with self.lock:
                self.next_start = max(self.next_start, self.clock() + delay)


def _post(client: httpx.Client, url: str, offset: int) -> dict:
    body = {"appliedFacets": {}, "limit": PAGE, "offset": offset, "searchText": ""}
    for wait in (*PAGE_RETRY_WAITS, None):
        try:
            resp = client.post(url, json=body, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        except httpx.HTTPError as exc:
            raise BoardError(f"workday: request failed: {type(exc).__name__}: {exc}", retryable=True) from exc
        if resp.status_code != 429 or wait is None:
            break
        SLEEP(retry_after(resp, wait))
    if resp.status_code != 200:   # a 429 here was already asked again in place: no board restart
        raise BoardError(f"HTTP {resp.status_code} from {url}",
                         retryable=resp.status_code == 429 or resp.status_code >= 500,
                         retry_board=resp.status_code != 429)
    try:
        data = resp.json()
    except ValueError as exc:
        raise BoardError(f"invalid JSON from {url}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("jobPostings"), list):
        raise BoardError("workday: unexpected payload shape")
    return data


def fetch(board: str, client: httpx.Client | None = None, *, today: date | None = None,
          max_pages: int = MAX_PAGES) -> list[Job]:
    """Every posting of the board (up to Workday's 2,000). `max_pages=1` is a liveness probe for discovery."""
    url = base_url(board) + "/jobs"
    today = today or datetime.now(UTC).date()
    own = client is None
    client = client or httpx.Client(timeout=TIMEOUT, follow_redirects=True)
    jobs: dict[str, Job] = {}
    try:
        first = _post(client, url, 0)
        total = int(first.get("total") or 0)
        pages = [first]
        for n in range(1, min(max_pages, -(-total // PAGE))):
            SLEEP(PAUSE)
            pages.append(_post(client, url, n * PAGE))
    finally:
        if own:
            client.close()
    for page in pages:
        for p in page["jobPostings"]:
            title, path = (p.get("title") or "").strip(), p.get("externalPath") or ""
            if not title or not path:   # the list sometimes holds stubs with only bulletFields
                continue
            loc = p.get("locationsText") or ""
            jobs[path] = Job(
                id=job_id(Ats.WORKDAY.value, board, path), ats=Ats.WORKDAY.value, board=board,
                external_id=path, company=board.split(".", 1)[0], title=title,
                url=public_url(board, path), location_raw=loc, country=location_country(loc, path),
                remote="remote" if remote_kind(loc.split(",")[-1]) == "remote" else "",
                posted_at=posted_date(p.get("postedOn", ""), today), description="",
            )
    return list(jobs.values())
