"""Messages to the owner himself (Telegram): the daily digest and a failed-run alert. Never to anyone else,
and never an application or outreach. Off unless preferences.yaml notify.telegram is true and both
TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are in the environment. A failed send never fails the caller."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlencode

import httpx

from jobcopilot import config

API = "https://api.telegram.org/bot{token}/sendMessage"
LIMIT = 3500   # Telegram allows 4096 characters


def enabled() -> tuple[bool, str]:
    if not (config.preferences().get("notify") or {}).get("telegram"):
        return False, "notify.telegram is off in preferences.yaml"
    if not (os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID")):
        return False, "TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID is not set"
    return True, ""


def send(text: str, *, client: httpx.Client | None = None) -> str:
    """Returns "sent", or the reason nothing was sent."""
    ok, why = enabled()
    if not ok:
        return f"not sent: {why}"
    try:
        post = (client or httpx).post
        r = post(API.format(token=os.environ["TELEGRAM_BOT_TOKEN"]), timeout=20,
                 data={"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": text[:LIMIT], "disable_web_page_preview": "true"})
        return "sent" if r.status_code == 200 else f"not sent: Telegram answered HTTP {r.status_code}"
    except httpx.HTTPError as exc:
        return f"not sent: {type(exc).__name__}"


# A source counts as failing when at least this many of its boards failed and they outnumber the ones read.
# Engineering starting values, not measured facts.
FAILING_MIN = 10
STALE_HOURS = 30   # the watchdog's own limit for a missing collect (deploy/oracle/watch.sh)


def run_health(data_dir: Path, now: datetime) -> list[str]:
    """Warnings from the last collect's data/run_health.json, so a broken source reaches the digest
    instead of waiting in the report: no record, a stale run, a failed feed, a mostly failing ATS."""
    import json
    path = data_dir / "run_health.json"
    try:
        h = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ["Run health: no data/run_health.json; the last collect left no record."]
    out = []
    try:
        finished = datetime.fromisoformat(str(h.get("finished") or h.get("started") or ""))
        if finished.tzinfo is None:
            finished = finished.replace(tzinfo=timezone.utc)
        hours = (now - finished).total_seconds() / 3600
        if hours > STALE_HOURS:
            out.append(f"last collect finished {finished.date().isoformat()}, {hours:.0f} hours ago")
    except ValueError:
        out.append("the last collect has no readable finish time")
    feeds = sorted({f.split(":", 2)[1] for f in h.get("boards_failed") or [] if f.startswith("feed:")})
    if feeds:
        out.append("feeds failed: " + ", ".join(feeds))
    held = data_dir / "site_jobs.jsonl.rejected"   # written by the publish shrink guard, when it is merged
    if held.exists():
        out.append("the last site file was held back as too small (data/site_jobs.jsonl.rejected); the site shows the previous jobs")
    for ats, st in sorted((h.get("per_ats") or {}).items()):
        ok, failed = int(st.get("ok", 0)), int(st.get("failed", 0))
        if ats != "feed" and failed >= FAILING_MIN and failed > ok:
            out.append(f"{ats}: {ok} boards read, {failed} failed")
    return ["Run health: " + "; ".join(out) + "."] if out else []


def digest(data_dir: Path, today: str) -> str:
    """Today's shortlist in a few lines: counts, then the jobs first seen today."""
    from datetime import date

    from jobcopilot.apply import daily, followup
    from jobcopilot.shortlist import build as sb
    from jobcopilot.shortlist.rules import APPLY_NOW

    from jobcopilot.shortlist import watchlist

    view = sb.view(sb.read_jobs(data_dir / "site_jobs.jsonl"), market="all")
    # the same order as the site: best match first, moved by what the owner's decisions and labels teach
    from jobcopilot.match import learn
    from jobcopilot.models import Job
    from jobcopilot.site import store

    learned = learn.load(store.labels_path(), store.events_path())
    boost = {}
    if learned.enabled:
        for j, a in view["assessed"]:
            if a.klass != "SKIP":
                d = learned.delta(Job.from_dict(j))
                if d:
                    boost[j["id"]] = d
    events = store.read_events(store.events_path())
    decisions = store.latest_decisions(events)
    hidden = {job_id for job_id, action in decisions.items() if action in ("applied", "skipped")}
    rows = sb.rows(view["assessed"], view["rules"], boost=boost, hidden=hidden)
    watch = watchlist.load(data_dir)
    new = [(j, a) for j, a, _ in rows if str(j.get("first_seen") or "")[:10] == today]
    apply_now = sum(1 for _, a, _ in rows if a.klass == APPLY_NOW)
    notify_prefs = config.preferences().get("notify") or {}
    site = (os.environ.get("JOBCOPILOT_SITE_URL") or notify_prefs.get("site_url") or "").rstrip("/")
    lines = [f"Job Copilot {today}: {len(rows)} roles on the shortlist in every market, {apply_now} APPLY NOW, {len(new)} new today."]
    try:
        local_day = date.fromisoformat(today)
    except ValueError:
        local_day = None
    if local_day:
        progress = daily.progress(events, local_day)
        status = "Goal complete." if progress.complete else "Open Job Copilot, choose a role, and mark it I applied after submitting."
        lines.append(f"{progress.summary} (IST). Goal met on {progress.days_met} of the last 7 days. {status}")
        if site:
            lines.append(f"{site}{daily.SHORTLIST_PATH}")
    # a new role at an employer on the watchlist comes first: that is the same-day signal
    new.sort(key=lambda p: f"{p[0].get('ats')}:{p[0].get('board')}".lower() not in watch)
    for j, a in new[:12]:
        mark = " [watched employer]" if f"{j.get('ats')}:{j.get('board')}".lower() in watch else ""
        link = j.get("url")
        if site:
            link = f"{site}/jobs/{quote(j['id'], safe='')}/pack?" + urlencode({"back": daily.SHORTLIST_PATH})
        lines.append(f"- {a.klass}{mark}: {j.get('title')} at {j.get('company')} ({j.get('country')}) {link}")
    # follow-ups due today from the reach plan (day 5 and day 12): a reminder to the owner, nothing is sent
    due = followup.due_today(events, decisions, local_day) if local_day else []
    if due:
        lines.append(f"Follow-ups due today ({len(due)}), drafts only, you send them:")
        lines += [f"- {r['title']} at {r['company']} (applied {r['on']}, day {r['days']})" for r in due[:12]]
    if site:
        lines.append(f"{site}/shortlist")
        if due:
            lines.append(f"{site}/applied")
    lines += run_health(data_dir, datetime.now(timezone.utc))
    stale = sb.visa_rules_status(today)
    if stale["warning"]:
        lines.append(stale["warning"])
    return "\n".join(lines).replace("\u2014", "-")
