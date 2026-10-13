"""Norway NAV job feed (pam-stilling-feed). Auth: Bearer token. Terms honoured here:
- an ad marked inactive is dropped (and never fetched);
- contact data (contactList and similar) is never read into a Job, so it cannot be exposed."""

from __future__ import annotations

import httpx

from jobcopilot.collect.common import BoardError, html_to_text, iso_date
from jobcopilot.collect.feeds.base import PAGE_PAUSE, pause
from jobcopilot.collect.feeds.keyed import json_body, request, require
from jobcopilot.models import DESCRIPTION_LIMIT, Ats, Job, job_id

SOURCE = "nav_no"
BASE = "https://pam-stilling-feed.nav.no"
FEED_URL = BASE + "/api/v1/feed"
ENTRY_URL = BASE + "/api/v1/feedentry/{uuid}"
ENV = ["NAV_FEED_TOKEN"]


def fetch(client: httpx.Client | None = None, *, env=None, max_pages: int = 2, max_entries: int = 100,
          pause_s: float = PAGE_PAUSE) -> list[Job]:
    token = require(SOURCE, ENV, env)["NAV_FEED_TOKEN"]
    auth = {"Authorization": f"Bearer {token}"}
    jobs: list[Job] = []
    url, params = FEED_URL, None
    for _ in range(max_pages):
        data = json_body(request("GET", url, client=client, headers=auth, params=params), SOURCE)
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise BoardError("nav_no: unexpected payload shape")
        for item in items:
            if len(jobs) >= max_entries:
                return jobs
            try:
                meta = item.get("_feed_entry") or {}
                if str(meta.get("status") or "ACTIVE").upper() != "ACTIVE":
                    continue
                uuid = str(meta.get("uuid") or item["id"])
                pause(pause_s)
                e = json_body(request("GET", ENTRY_URL.format(uuid=uuid), client=client, headers=auth), SOURCE)
                if str(e.get("status") or "ACTIVE").upper() != "ACTIVE":
                    continue
                employer = e.get("employer") or {}
                jobs.append(Job(
                    id=job_id(Ats.FEED.value, SOURCE, uuid), ats=Ats.FEED.value, board=SOURCE, external_id=uuid,
                    company=e.get("businessName") or employer.get("name") or "", title=e["title"].strip(),
                    url=e.get("link") or item.get("url") or f"https://arbeidsplassen.nav.no/stillinger/stilling/{uuid}",
                    location_raw=", ".join(x for x in (e.get("municipal"), e.get("county")) if x), country="NO",
                    employment_type=e.get("jobtime") or "", posted_at=iso_date(e.get("published")),
                    description=html_to_text(e.get("description") or "")[:DESCRIPTION_LIMIT],
                ))
            except (KeyError, TypeError, AttributeError) as exc:
                raise BoardError(f"nav_no: malformed entry: {exc!r}") from exc
        nxt = data.get("next_url")
        if not nxt:
            break
        url, params = nxt, None
        pause(pause_s)
    return jobs
