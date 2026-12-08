"""Application progress from the existing portal event log."""

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from jobcopilot import config

INDIA_TIME = timezone(timedelta(hours=5, minutes=30))
SHORTLIST_PATH = "/shortlist?market=all&focus=ai"


def application_day(timestamp: str) -> date:
    stamp = datetime.fromisoformat(timestamp)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(INDIA_TIME).date()


@dataclass(frozen=True)
class Progress:
    count: int
    target: int
    days_met: int

    @property
    def complete(self) -> bool:
        return self.count >= self.target

    @property
    def summary(self) -> str:
        return f"{self.count} of {self.target} applications today"


def progress(events: list[dict], today: date) -> Progress:
    target = max(1, int((config.preferences().get("applications") or {}).get("daily_target", 1)))
    first_days = {}
    for event in events:
        job_id = event.get("job_id")
        if event.get("type") != "applied" or not job_id:
            continue
        try:
            day = application_day(str(event.get("ts") or ""))
        except ValueError:
            continue
        first_days[job_id] = min(day, first_days.get(job_id, day))

    counts = Counter(first_days.values())
    days_met = sum(counts[today - timedelta(days=offset)] >= target for offset in range(7))
    return Progress(counts[today], target, days_met)
