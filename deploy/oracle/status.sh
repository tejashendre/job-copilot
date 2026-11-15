#!/bin/bash
# Read-only health report of Job Copilot on the VPS. Changes nothing; prints no secret (only the
# NAMES of the keys set in .env). Run by .github/workflows/sync-oracle.yml over SSH, or by hand:
#   sudo bash deploy/oracle/status.sh [hostname]
set -u
JC_HOME=${JC_HOME:-/srv/jobcopilot}
REPO=${REPO:-/opt/jobcopilot}
HOST=${1:-}
# No hostname given: take the one Nginx serves for the site (the server that proxies to port 8000).
if [ -z "$HOST" ]; then
  conf=$(grep -RlE 'proxy_pass\s+http://127\.0\.0\.1:8000' /etc/nginx/sites-enabled/ /etc/nginx/conf.d/ 2>/dev/null | head -n 1)
  if [ -n "$conf" ]; then
    HOST=$(grep -hE '^\s*server_name\s' "$conf" | head -n 1 | awk '{print $2}' | tr -d ';')
  fi
fi
case "$HOST" in *[!A-Za-z0-9.-]*) HOST="";; esac

section() { echo; echo "== $1"; }

section "time and code"
date -u +%Y-%m-%dT%H:%M:%SZ
echo "code: $(git -C "$REPO" rev-parse --short HEAD 2>/dev/null || echo unknown) ($(git -C "$REPO" log -1 --format=%cI 2>/dev/null || true))"

section "machine"
uptime
free -h | sed -n 1,3p
df -h "$JC_HOME" | sed -n 2p

section "units"
for u in jobcopilot-site.service jobcopilot-collect.timer jobcopilot-collect.service jobcopilot-backup.timer jobcopilot-watch.timer nginx.service; do
  echo "$u: $(systemctl is-active "$u" 2>&1), $(systemctl is-enabled "$u" 2>&1)"
done
systemctl list-timers 'jobcopilot-*' --no-pager 2>&1 | sed -n 1,4p
echo "last collect result: $(systemctl show jobcopilot-collect.service -p Result -p ExecMainStatus -p ExecMainExitTimestamp 2>&1 | tr '\n' ' ')"

section "site"
echo "container: $(docker ps --filter name=site --format '{{.Names}} {{.Status}}' 2>&1 | head -n 3 | tr '\n' ';')"
echo "direct  http://127.0.0.1:8000/healthz -> $(curl -s -o /dev/null -m 10 -w '%{http_code}' http://127.0.0.1:8000/healthz 2>&1)"
echo "direct  http://127.0.0.1:8000/login   -> $(curl -s -o /dev/null -m 10 -w '%{http_code}' http://127.0.0.1:8000/login 2>&1)"
if [ -n "$HOST" ]; then
  echo "nginx   http://$HOST/healthz (port 80)   -> $(curl -s -o /dev/null -m 10 -w '%{http_code}' -H "Host: $HOST" http://127.0.0.1/healthz 2>&1)"
  echo "nginx   https://$HOST/healthz (port 443) -> $(curl -sk -o /dev/null -m 10 -w '%{http_code}' --resolve "$HOST:443:127.0.0.1" "https://$HOST/healthz" 2>&1)"
  echo "public  https://$HOST/healthz            -> $(curl -s -o /dev/null -m 15 -w '%{http_code}' "https://$HOST/healthz" 2>&1)"
  echo "certificate served on 443 for $HOST:"
  echo | timeout 10 openssl s_client -connect 127.0.0.1:443 -servername "$HOST" 2>/dev/null \
    | openssl x509 -noout -subject -issuer -enddate -ext subjectAltName 2>/dev/null | sed 's/^/  /'
  echo "nginx server_name lines:"
  grep -RhE '^\s*(server_name|listen|ssl_certificate)\s' /etc/nginx/sites-enabled/ /etc/nginx/conf.d/ 2>/dev/null | sort | uniq -c | sed 's/^/  /'
  echo "nginx -t: $(nginx -t 2>&1 | tr '\n' ' ')"
fi
echo "site log (last 15 lines):"
(cd "$REPO" && docker compose logs --no-color --tail 15 site 2>&1) | cut -c1-300 | sed 's/^/  /'

section "data and state"
for f in data/site_jobs.jsonl data/run_health.json data/collect_report.txt data/jobs_live.jsonl state/eval_labels.csv state/events.jsonl; do
  if [ -f "$JC_HOME/$f" ]; then
    echo "$f: $(stat -c '%s bytes, modified %y' "$JC_HOME/$f" | cut -d. -f1), $(wc -l < "$JC_HOME/$f") lines"
  else
    echo "$f: MISSING"
  fi
done
echo "newest backup: $(ls -1t "$JC_HOME"/backups/ 2>/dev/null | head -n 1)"
echo "keys set in .env (names only): $(grep -E '^[A-Z_]+=.+' "$JC_HOME/.env" 2>/dev/null | cut -d= -f1 | tr '\n' ' ')"

section "last collect report"
sed -n 1,16p "$JC_HOME/data/collect_report.txt" 2>/dev/null || echo "none"

section "collect journal (last 25 lines)"
journalctl -u jobcopilot-collect.service --no-pager -n 25 2>&1 | cut -c1-300
exit 0
