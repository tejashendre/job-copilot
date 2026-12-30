#!/bin/bash
# Daily collect inside the container (run by the host's jobcopilot-collect.timer).
# Same steps as .github/workflows/collect.yml, but the working file and caches live on the VPS volume.
set -euo pipefail
cd /app
# A failed run tells the owner (Telegram, when configured); the alert itself can never fail the run further.
trap 'python -m jobcopilot notify --failure "See journalctl -u jobcopilot-collect on the VPS." || true' ERR
mkdir -p data .cache

# Registry rows come from the image (main), run state (tiers, stats) from the volume's last copy.
# Merged in a scratch folder and moved in whole, so an interrupted run never loses the state.
scratch=$(mktemp -d)
cp seed/companies.csv "$scratch/companies.csv"
if [ -f data/companies.csv ]; then
  python -m jobcopilot merge-state --state data/companies.csv --data-dir "$scratch"
fi
cp "$scratch/companies.csv" data/companies.csv.new
mv data/companies.csv.new data/companies.csv
rm -rf "$scratch"

if ! ls .cache/esco/skills_*.csv >/dev/null 2>&1; then
  python -c "from jobcopilot.enrich import esco; print(esco.download(), 'ESCO skills')"
fi

# The official sponsor registers (UK licensed sponsors, IND recognised sponsors): flag registry employers for the
# visa engine's licence check and save data/sponsor_registers.json, the per-job evidence the apply queue and the
# site show. Flags only (no board discovery); a register that cannot be read leaves the run as it was.
python -m jobcopilot sponsors --discover-limit 0 > /tmp/sponsors.txt 2>&1 || echo "sponsors: registers not read" >> /tmp/sponsors.txt

python -m jobcopilot collect | tee data/collect_report.txt
cat /tmp/sponsors.txt >> data/collect_report.txt

# AI steps (ARCHITECTURE section 6): S2 triage with the form pre-read, then S3 dossiers, on the free
# providers whose keys are in .env. Neither may fail the run: without keys or with every quota spent
# the jobs wait for tomorrow. Only config/capability_profile.md and posting text go to a provider.
python -m jobcopilot triage --limit 200 | tee -a data/collect_report.txt || echo "triage skipped" | tee -a data/collect_report.txt
python -m jobcopilot dossier --limit 30 | tee -a data/collect_report.txt || echo "dossier skipped" | tee -a data/collect_report.txt

# The Europe shortlist as a file next to the data, the label check, then the digest. None may fail the run.
python -m jobcopilot shortlist --today "$(date -u +%F)" | tee -a data/collect_report.txt || echo "shortlist skipped" | tee -a data/collect_report.txt
python -m jobcopilot eval-shortlist | tee -a data/collect_report.txt || echo "eval-shortlist skipped" | tee -a data/collect_report.txt
python -m jobcopilot notify || true
