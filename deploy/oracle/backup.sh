#!/bin/bash
# Daily backup of what cannot be rebuilt: decisions (events.jsonl), labels, and the registry state.
# Jobs and caches are rebuilt by the next collect, so they are not backed up. Keeps 30 days.
set -euo pipefail
JC_HOME=${JC_HOME:-/srv/jobcopilot}
out="$JC_HOME/backups/jobcopilot-$(date -u +%Y%m%d).tar.gz"
tar -czf "$out.tmp" -C "$JC_HOME" state data/companies.csv 2>/dev/null || tar -czf "$out.tmp" -C "$JC_HOME" state
mv "$out.tmp" "$out"
find "$JC_HOME/backups" -name 'jobcopilot-*.tar.gz' -mtime +30 -delete
echo "backup: $out"
