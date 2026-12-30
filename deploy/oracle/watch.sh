#!/bin/bash
# Self-healing on the VPS, run every 15 minutes by jobcopilot-watch.timer. Free: it uses no GitHub minutes.
#   1. The site does not answer /healthz twice in a row: recreate the container.
#   2. No collect has finished for STALE_HOURS and none is running: start one (at most once in 12 hours).
#   3. Free disk space is under four times the working file plus 3 GB (what one collect needs): say so, once a day.
# Each repair tells the owner on Telegram when that is configured (jobcopilot notify). Never touches data or state.
set -uo pipefail
REPO=$(cd "$(dirname "$0")/../.." && pwd)
JC_HOME=${JC_HOME:-/srv/jobcopilot}
STALE_HOURS=${STALE_HOURS:-30}
MARK="$JC_HOME/watch"
mkdir -p "$MARK"
cd "$REPO"

say() {   # one line to the journal, and to Telegram through whichever container can run
  echo "watch: $1"
  JC_HOME=$JC_HOME docker compose run --rm --no-deps -T site python -m jobcopilot notify --failure "$1" >/dev/null 2>&1 || true
}

healthy() { curl -fsS -m 10 http://127.0.0.1:8000/healthz >/dev/null 2>&1; }

if healthy; then
  rm -f "$MARK/site_down"
elif [ -f "$MARK/site_down" ]; then
  # second miss in a row (15 minutes apart): a restart or deploy in progress would have recovered by now
  JC_HOME=$JC_HOME docker compose up -d --force-recreate site >/dev/null 2>&1
  sleep 20
  if healthy; then say "The site did not answer and was restarted; it answers again."; rm -f "$MARK/site_down"
  else say "The site does not answer and a restart did not fix it. Check: sudo docker compose logs --tail 50 site"; fi
else
  touch "$MARK/site_down"
fi

health="$JC_HOME/data/run_health.json"
if [ -f "$health" ] && ! systemctl is-active --quiet jobcopilot-collect.service; then
  age=$(( ( $(date +%s) - $(stat -c %Y "$health") ) / 3600 ))
  recent=$(find "$MARK" -name collect_started -mmin -720 2>/dev/null | head -n 1)
  if [ "$age" -ge "$STALE_HOURS" ] && [ -z "$recent" ]; then
    touch "$MARK/collect_started"
    systemctl start --no-block jobcopilot-collect.service
    say "No collect finished for ${age} hours, so one was started on the server."
  fi
fi

# The save at the end of a collect holds three copies of the working file. Two GitHub runs died that way
# (7 and 10 Nov 2026), so the server warns before its disk gets there. Read-only: it frees nothing itself.
have=$(df --output=avail -k "$JC_HOME" 2>/dev/null | tail -n 1 | tr -d ' ')
size=$(du -k "$JC_HOME/data/jobs_live.jsonl" 2>/dev/null | cut -f1)
need=$(( ${size:-0} * 4 + 3 * 1024 * 1024 ))
if [ -n "$have" ] && [ "$have" -lt "$need" ] && [ -z "$(find "$MARK" -name disk_low -mmin -1440 2>/dev/null | head -n 1)" ]; then
  touch "$MARK/disk_low"
  say "Disk space is low: $(( have / 1024 )) MB free, the next collect needs about $(( need / 1024 )) MB."
fi
exit 0
