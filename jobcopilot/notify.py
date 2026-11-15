"""Messages to Tejas himself (Telegram): the daily digest and a failed-run alert. Never to anyone else,
and never an application or outreach. Off unless preferences.yaml notify.telegram is true and both
TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are in the environment. A failed send never fails the caller."""

from __future__ import annotations

import os
from pathlib import Path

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


def digest(data_dir: Path, today: str) -> str:
    """Today's shortlist in a few lines: counts, then the jobs first seen today."""
    from jobcopilot.shortlist import build as sb
    from jobcopilot.shortlist.rules import APPLY_NOW

    view = sb.view(sb.read_jobs(data_dir / "site_jobs.jsonl"))
    rows = sb.rows(view["assessed"], view["rules"])
    new = [(j, a) for j, a, _ in rows if str(j.get("first_seen") or "")[:10] == today]
    apply_now = sum(1 for _, a, _ in rows if a.klass == APPLY_NOW)
    lines = [f"Job Copilot {today}: {len(rows)} Europe roles on the shortlist, {apply_now} APPLY NOW, {len(new)} new today."]
    for j, a in new[:12]:
        lines.append(f"- {a.klass}: {j.get('title')} at {j.get('company')} ({j.get('country')}) {j.get('url')}")
    site = os.environ.get("JOBCOPILOT_SITE_URL", "").rstrip("/")
    if site:
        lines.append(f"{site}/shortlist")
    stale = sb.visa_rules_status(today)
    if stale["warning"]:
        lines.append(stale["warning"])
    return "\n".join(lines).replace("\u2014", "-")
