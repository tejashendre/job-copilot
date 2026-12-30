"""Follow-up reminders (slice 6.1): which applied jobs need a follow-up, from the owner's own events.

The days come from the reach plan (dossier FOLLOW_UP_DAYS: day 5 and day 12, then stop). This only
tells the owner; it never writes or sends a follow-up to anyone. Used by the /applied page and the daily
Telegram digest, so both say the same thing.
"""

from __future__ import annotations

from datetime import date

from jobcopilot.dossier.build import FOLLOW_UP_DAYS


def rows(events: list[dict], latest: dict[str, str], today: date, urls: dict[str, str] | None = None) -> list[dict]:
    """One row per job whose latest decision is "applied", newest application first.
    `latest` is job_id -> last decision (store.latest_decisions); `urls` maps job ids still on the site."""
    urls = urls or {}
    out: dict[str, dict] = {}
    for e in events:
        jid = e.get("job_id")
        if e.get("type") != "applied" or not jid or latest.get(jid) != "applied":
            continue
        on = str(e.get("ts") or "")[:10]
        try:
            days = (today - date.fromisoformat(on)).days
        except ValueError:
            continue
        due = next((d for d in FOLLOW_UP_DAYS if days <= d), None)
        if due is not None and due > days:
            nxt = f"follow up on day {due} (in {due - days} days)"
        elif due == days:
            nxt = "follow up today"
        else:
            nxt = "both follow-ups are past: stop"
        payload = e.get("payload") or {}
        out[jid] = {"id": jid, "title": payload.get("title", ""), "company": payload.get("company", ""),
                    "on": on, "days": days, "url": urls.get(jid, ""), "open": jid in urls,
                    "due_today": due == days, "next": nxt}
    return sorted(out.values(), key=lambda r: r["days"])


def due_today(events: list[dict], latest: dict[str, str], today: date) -> list[dict]:
    """The rows whose follow-up day is today."""
    return [r for r in rows(events, latest, today) if r["due_today"]]
