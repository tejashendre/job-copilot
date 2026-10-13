"""Layer B feeds: national and remote job feeds for employers without a public ATS board.
Each module exposes `fetch(client=None, ...) -> list[Job]` with `ats="feed"` and `board` set to the source
name, and raises `BoardError` on any failure (an empty list is always a successful empty read).
Feed jobs expire after `freshness.feed_job_expiry_days` unless seen again: see `expire_feed_jobs`."""

from __future__ import annotations

from jobcopilot.collect.common import BoardError
from jobcopilot.collect.feeds import (adzuna, arbeitnow, france_travail, himalayas, jobicy, jobtech_se, nav_no,
                                      reed, remoteok, remotive)
from jobcopilot.collect.feeds.base import expire_feed_jobs
from jobcopilot.collect.feeds.keyed import KeyedResult, MissingKey

FEEDS = {
    "jobtech_se": jobtech_se.fetch,
    "himalayas": himalayas.fetch,
    "remotive": remotive.fetch,
    "jobicy": jobicy.fetch,
    "arbeitnow": arbeitnow.fetch,
    "remoteok": remoteok.fetch,
}

# Keyed feeds: keys from environment variables only. A missing key skips the feed (reported, not an error).
KEYED_FEEDS = {
    "reed": reed.fetch,
    "adzuna": adzuna.fetch,
    "france_travail": france_travail.fetch,
    "nav_no": nav_no.fetch,
}


def fetch_keyed(client=None, env=None, names: list[str] | None = None) -> KeyedResult:
    """Run every keyed feed that has its key. `skipped` goes to run health as "feed: missing NAME"."""
    result = KeyedResult()
    for name in names or KEYED_FEEDS:
        try:
            result.jobs.extend(KEYED_FEEDS[name](client, env=env))
            result.ok.append(name)
        except MissingKey as exc:
            result.skipped.append(str(exc))
        except BoardError as exc:
            result.failed.append(f"{name}: {exc}")
    return result


__all__ = ["BoardError", "FEEDS", "KEYED_FEEDS", "KeyedResult", "MissingKey", "expire_feed_jobs", "fetch_keyed"]
