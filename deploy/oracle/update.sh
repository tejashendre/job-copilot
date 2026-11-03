#!/bin/bash
# Pull main, rebuild, restart the site. The next timer run collects with the new code.
set -euo pipefail
REPO=$(cd "$(dirname "$0")/../.." && pwd)
cd "$REPO"
git pull --ff-only origin main
JC_HOME=${JC_HOME:-/srv/jobcopilot} docker compose build
systemctl restart jobcopilot-site.service
echo "updated to $(git rev-parse --short HEAD)"
