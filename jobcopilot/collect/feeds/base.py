"""Shared pieces for the layer B feeds: paging politeness, salary period names, freshness expiry."""

from __future__ import annotations

import time
from datetime import date, datetime, timezone

from jobcopilot import config
from jobcopilot.models import Ats, Job, Status

PAGE_PAUSE = 1.0  # seconds between pages of one feed; tests pass pause=0

_PERIODS = {"annual": "year", "yearly": "year", "year": "year", "monthly": "month", "month": "month",
            "weekly": "week", "daily": "day", "day": "day", "hourly": "hour", "hour": "hour"}


def pause(seconds: float) -> None:
    if seconds > 0:
        time.sleep(seconds)


def salary_period(value: str) -> str:
    return _PERIODS.get((value or "").strip().lower(), "")


def number(value) -> float | None:
    """A positive salary figure, or None: feeds send 0, "0", "" and null for unknown."""
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def epoch_to_ms(value) -> int | None:
    """Epoch seconds as a number or string -> milliseconds for `iso_date`."""
    try:
        return int(float(value) * 1000)
    except (TypeError, ValueError):
        return None


def expiry_days() -> int:
    return int(config.preferences()["freshness"]["feed_job_expiry_days"])


def expire_feed_jobs(jobs: list[Job], today: date | None = None, days: int | None = None) -> list[Job]:
    """Close feed jobs not seen for `days` days (default: preferences freshness.feed_job_expiry_days).

    Returns the jobs that were closed by this call. Only `ats="feed"` jobs are touched: an employer
    board job is closed by absence from a successful fetch, never by age. A job with no readable
    `last_seen` is left alone, since unknown must not close it.
    """
    today = today or datetime.now(timezone.utc).date()
    days = expiry_days() if days is None else days
    closed = []
    for job in jobs:
        if job.ats != Ats.FEED.value or job.status == Status.CLOSED.value:
            continue
        try:
            last = date.fromisoformat(job.last_seen[:10])
        except ValueError:
            continue
        if (today - last).days >= days:
            job.status = Status.CLOSED.value
            closed.append(job)
    return closed
