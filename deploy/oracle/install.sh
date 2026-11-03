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

# Seed the site with the last published data, so it shows jobs before the VPS's first collect finishes.
# The repository is private: the deploy workflow fetches the data branch with its token into refs/jc/data
# (the clone keeps no token). A manual install falls back to fetching origin with your own credentials.
# Only missing files are written; a finished collect replaces them.
DATA_REF=""
if git -C "$REPO" rev-parse --verify -q refs/jc/data >/dev/null; then
  DATA_REF=refs/jc/data
elif git -C "$REPO" fetch --quiet --depth=1 origin data 2>/dev/null; then
  DATA_REF=FETCH_HEAD
fi
if [ -n "$DATA_REF" ]; then
  for f in companies.csv site_jobs.jsonl run_health.json; do
    [ -f "$JC_HOME/data/$f" ] && continue
    if git -C "$REPO" show "$DATA_REF:data/$f" > "$JC_HOME/data/$f.new" 2>/dev/null; then
      mv "$JC_HOME/data/$f.new" "$JC_HOME/data/$f"
      echo "seeded $JC_HOME/data/$f from the data branch"
    else
      rm -f "$JC_HOME/data/$f.new"
    fi
  done
  chown -R 1000:1000 "$JC_HOME/data"
else
  echo "warning: could not read the data branch; the site stays empty until the first collect finishes"
fi

cd "$REPO"
JC_HOME=$JC_HOME docker compose build

for unit in "$REPO"/deploy/oracle/systemd/*; do
  sed -e "s#@REPO@#$REPO#g" -e "s#@JC_HOME@#$JC_HOME#g" "$unit" > "/etc/systemd/system/$(basename "$unit")"
done
systemctl daemon-reload
systemctl enable --now jobcopilot-site.service jobcopilot-collect.timer jobcopilot-backup.timer

echo "installed. Site: ssh -L 8000:127.0.0.1:8000 <vps> then open http://localhost:8000"
echo "first collect now (optional): sudo systemctl start jobcopilot-collect.service; journalctl -fu jobcopilot-collect"
