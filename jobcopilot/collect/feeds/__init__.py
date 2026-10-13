"""Layer B feeds: national and remote job feeds for employers without a public ATS board.
Each module exposes `fetch(client=None, ...) -> list[Job]` with `ats="feed"` and `board` set to the source
name, and raises `BoardError` on any failure (an empty list is always a successful empty read).
Feed jobs expire after `freshness.feed_job_expiry_days` unless seen again: see `expire_feed_jobs`."""

from __future__ import annotations

from jobcopilot.collect.common import BoardError
from jobcopilot.collect.feeds import arbeitnow, himalayas, jobicy, jobtech_se, remoteok, remotive
from jobcopilot.collect.feeds.base import expire_feed_jobs

FEEDS = {
    "jobtech_se": jobtech_se.fetch,
    "himalayas": himalayas.fetch,
    "remotive": remotive.fetch,
    "jobicy": jobicy.fetch,
    "arbeitnow": arbeitnow.fetch,
    "remoteok": remoteok.fetch,
}

__all__ = ["BoardError", "FEEDS", "expire_feed_jobs"]
