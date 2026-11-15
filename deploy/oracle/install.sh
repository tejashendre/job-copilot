#!/bin/bash
# One-time setup on the Oracle VPS. Run from the repo clone, as a user with sudo:
#   git clone https://github.com/tejashendre/job-copilot.git /opt/jobcopilot && cd /opt/jobcopilot
#   sudo bash deploy/oracle/install.sh
# Safe to run again: it never overwrites .env, data/, cache/ or state/.
set -euo pipefail
REPO=$(cd "$(dirname "$0")/../.." && pwd)
JC_HOME=${JC_HOME:-/srv/jobcopilot}

command -v docker >/dev/null || { echo "Docker is missing: install Docker Engine and the compose plugin first (docs/ORACLE_DEPLOY.md step 1)"; exit 1; }
docker compose version >/dev/null || { echo "The docker compose plugin is missing (docs/ORACLE_DEPLOY.md step 1)"; exit 1; }

mem_gb=$(awk '/MemTotal/ {printf "%d", $2/1048576}' /proc/meminfo)
if [ "$mem_gb" -lt 6 ]; then
  echo "warning: ${mem_gb} GB RAM. Collect peaked at 3.1 GB on 27 Oct 2026; use an Ampere A1 shape with 6 GB or more."
fi

mkdir -p "$JC_HOME"/{data,cache,state,backups}
chown -R 1000:1000 "$JC_HOME"/data "$JC_HOME"/cache "$JC_HOME"/state   # uid of the container user
if [ ! -f "$JC_HOME/.env" ]; then
  install -m 600 "$REPO/.env.example" "$JC_HOME/.env"
  echo "created $JC_HOME/.env from .env.example: set JOBCOPILOT_SITE_PASSWORD (and any keys) before using the site"
fi
chmod 600 "$JC_HOME/.env"

# Labels made on the site live in state/. Seed them from the repo before the site can write one,
# otherwise the first label would create a file without the repo's earlier labels.
if [ ! -f "$JC_HOME/state/eval_labels.csv" ]; then
  install -o 1000 -g 1000 -m 644 "$REPO/config/eval_labels.csv" "$JC_HOME/state/eval_labels.csv"
fi

# Seed the site with the last published data on first install, so it is useful before the first collect.
if [ ! -f "$JC_HOME/data/site_jobs.jsonl" ] && git -C "$REPO" ls-remote --exit-code --heads origin data >/dev/null 2>&1; then
  git -C "$REPO" fetch --depth=1 origin data
  for f in companies.csv site_jobs.jsonl run_health.json; do
    git -C "$REPO" show "FETCH_HEAD:data/$f" > "$JC_HOME/data/$f" 2>/dev/null || rm -f "$JC_HOME/data/$f"
  done
  chown -R 1000:1000 "$JC_HOME/data"
  echo "seeded $JC_HOME/data from the data branch"
fi

cd "$REPO"
JC_HOME=$JC_HOME docker compose build

for unit in "$REPO"/deploy/oracle/systemd/*; do
  sed -e "s#@REPO@#$REPO#g" -e "s#@JC_HOME@#$JC_HOME#g" "$unit" > "/etc/systemd/system/$(basename "$unit")"
done
systemctl daemon-reload
systemctl enable --now jobcopilot-site.service jobcopilot-collect.timer jobcopilot-backup.timer jobcopilot-watch.timer

echo "installed. Site: ssh -L 8000:127.0.0.1:8000 <vps> then open http://localhost:8000"
echo "first collect now (optional): sudo systemctl start jobcopilot-collect.service; journalctl -fu jobcopilot-collect"
