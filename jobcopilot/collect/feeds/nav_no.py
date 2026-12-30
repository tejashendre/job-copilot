"""Norway NAV job feed (pam-stilling-feed). Auth: Bearer token. Terms honoured here:
- an ad marked inactive is dropped (and never fetched);
- contact data (contactList and similar) is never read into a Job, so it cannot be exposed.
The feed is a forward-only log of changes since June 2023 (1,000 per page, no backward link). The first run
starts at the newest page (`?last=true`); each run saves where it stopped in CURSOR_FILE and the next run
reads forward from there, so every change between runs is seen once."""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urljoin

import httpx

from jobcopilot.collect.common import BoardError, html_to_text, iso_date
from jobcopilot.collect.feeds.base import PAGE_PAUSE, pause
from jobcopilot.collect.feeds.keyed import json_body, request, require
from jobcopilot.models import DESCRIPTION_LIMIT, Ats, Job, job_id

SOURCE = "nav_no"
BASE = "https://pam-stilling-feed.nav.no"
FEED_URL = BASE + "/api/v1/feed"
ENTRY_URL = BASE + "/api/v1/feedentry/{uuid}"
PUBLIC_TOKEN_URL = BASE + "/api/publicToken"
ENV = ["NAV_FEED_TOKEN"]
CURSOR_FILE = Path("data/nav_no_cursor.txt")   # run state, next to the working file (VPS volume)
TOKEN_RE = re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")


def public_token(client: httpx.Client | None = None) -> str:
    """NAV rotates the feed's public token and publishes the current one as plain text (seen 18 Nov 2026:
    the stored token answered 401 two days after a rotation). Raises BoardError when none is found."""
    found = TOKEN_RE.search(request("GET", PUBLIC_TOKEN_URL, client=client).text)
    if not found:
        raise BoardError("nav_no: no token on the public token page")
    return found.group(0)


def _read_cursor(path: Path) -> str:
    try:
        url = path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return url if url.startswith(FEED_URL) else ""


def _save_cursor(path: Path, url: str) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(url + "\n", encoding="utf-8")
    except OSError:
        pass   # a lost cursor only means the next run starts at the newest page


def fetch(client: httpx.Client | None = None, *, env=None, max_pages: int = 10, max_entries: int = 300,
          pause_s: float = PAGE_PAUSE, cursor_file: str | Path | None = None) -> list[Job]:
    token = require(SOURCE, ENV, env)["NAV_FEED_TOKEN"]
    auth = {"Authorization": f"Bearer {token}"}
    cursor = Path(cursor_file) if cursor_file else CURSOR_FILE
    jobs: list[Job] = []
    url = _read_cursor(cursor)
    params = None if url else {"last": "true"}
    url = url or FEED_URL
    for _ in range(max_pages):
        resp = request("GET", url, client=client, headers=auth, params=params, ok=(200, 401))
        if resp.status_code == 401:   # stored token rotated out: take NAV's current public token, once
            auth = {"Authorization": f"Bearer {public_token(client)}"}
            resp = request("GET", url, client=client, headers=auth, params=params)
        data = json_body(resp, SOURCE)
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise BoardError("nav_no: unexpected payload shape")
        here = urljoin(BASE, data.get("feed_url") or "") if data.get("feed_url") else url
        for item in items:
            if len(jobs) >= max_entries:
                _save_cursor(cursor, here)   # re-read this page next run; job ids dedupe the overlap
                return jobs
            try:
                meta = item.get("_feed_entry") or {}
                if str(meta.get("status") or "ACTIVE").upper() != "ACTIVE":
                    continue
                uuid = str(meta.get("uuid") or item["id"])
                pause(pause_s)
                entry = json_body(request("GET", ENTRY_URL.format(uuid=uuid), client=client, headers=auth),
                                  SOURCE)
                if str(entry.get("status") or "ACTIVE").upper() != "ACTIVE":
                    continue
                # Live entries (19 Nov 2026) wrap the ad in "ad_content"; flat entries are read the same way.
                e = entry.get("ad_content") or entry
                employer = e.get("employer") or {}
                where = (e.get("workLocations") or [{}])[0] or {}
                place = [e.get("municipal") or where.get("city") or where.get("municipal"),
                         e.get("county") or where.get("county")]
                jobs.append(Job(
                    id=job_id(Ats.FEED.value, SOURCE, uuid), ats=Ats.FEED.value, board=SOURCE, external_id=uuid,
                    company=e.get("businessName") or employer.get("name") or "", title=e["title"].strip(),
                    url=e.get("link") or item.get("url") or f"https://arbeidsplassen.nav.no/stillinger/stilling/{uuid}",
                    location_raw=", ".join(dict.fromkeys(x for x in place if x)), country="NO",
                    employment_type=e.get("jobtime") or e.get("extent") or "", posted_at=iso_date(e.get("published")),
                    description=html_to_text(e.get("description") or "")[:DESCRIPTION_LIMIT],
                ))
            except (KeyError, TypeError, AttributeError) as exc:
                raise BoardError(f"nav_no: malformed entry: {exc!r}") from exc
        nxt = data.get("next_url")
        if not nxt:
            _save_cursor(cursor, here)   # newest page: read it again next run for what was added since
            break
        url, params = urljoin(BASE, nxt), None
        _save_cursor(cursor, url)
        pause(pause_s)
    return jobs
