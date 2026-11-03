# Oracle VPS: run Job Copilot by itself

After this, the VPS collects jobs every day at 05:17 UTC, drops jobs whose board no longer lists them
(feed jobs after 7 days), publishes the ranked site file, serves the Today and Label pages behind your
login, and backs up your decisions and labels every night. GitHub Actions is then no longer needed for
collection.

## What you need
- An Oracle Cloud VM. Use an **Ampere A1 (ARM) shape with 6 GB RAM or more** (Always Free allows up to
  4 OCPU / 24 GB). A collect run peaked at 3.1 GB on the full registry (27 Oct 2026); the 1 GB AMD micro
  shape is too small.
- Ubuntu 22.04 or 24.04 on it, and SSH access.
- About 10 GB free disk (image about 2 GB, working file and caches about 2 GB, backups small).

## 1. Install Docker (once)
```bash
curl -fsSL https://get.docker.com | sudo sh
```
This installs Docker Engine and the compose plugin. Check with `docker compose version`.

## 2. Install Job Copilot (once)
The repository is private: create a fine-grained GitHub token with read access to `tejashendre/job-copilot`
only, and use it when git asks for a password.
```bash
sudo git clone https://github.com/tejashendre/job-copilot.git /opt/jobcopilot
```
```bash
cd /opt/jobcopilot && sudo bash deploy/oracle/install.sh
```
The script creates `/srv/jobcopilot/` (data, cache, state, backups), copies the repo's labels to `state/eval_labels.csv`, copies `.env.example` to
`/srv/jobcopilot/.env` (mode 600) if it does not exist, seeds the site with the last published data from
the `data` branch, builds the image, and enables three systemd units: the site, the daily collect timer
and the daily backup timer. Running it again changes nothing that already exists.

## 3. Set the login and keys
```bash
sudo nano /srv/jobcopilot/.env
```
Set `JOBCOPILOT_SITE_PASSWORD` (a long random one of letters and digits only: compose reads `$` in this file as a variable). Without it the site refuses to start rather than
run open. Keyed feeds (Reed, Adzuna, France Travail) are optional; the AI keys are for phase 3. Then:
```bash
sudo systemctl restart jobcopilot-site
```

## 4. Open the site
The site listens on 127.0.0.1:8000 of the VPS only. From your laptop:
```bash
ssh -L 8000:127.0.0.1:8000 ubuntu@<vps-ip>
```
Then open http://localhost:8000 (Today) or http://localhost:8000/label (label mode).

Once you own a domain: point its A record at the VPS, open ports 80 and 443 in the Oracle security list
and the VM firewall, add `DOMAIN=jobs.example.com` to `/srv/jobcopilot/.env`, then:
```bash
cd /opt/jobcopilot && sudo docker compose --env-file /srv/jobcopilot/.env --profile https up -d caddy
```
Caddy fetches the HTTPS certificate itself. The site keeps its login.

## 5. First collect, then switch off the Actions schedule
```bash
sudo systemctl start jobcopilot-collect.service
```
```bash
journalctl -fu jobcopilot-collect
```
The first run downloads ESCO and the embedding model and reads every tier-1 board, so it is the slowest
(the Actions runs took 31-39 min). When it ends with a `site:` line, delete the `schedule:` block in
`.github/workflows/collect.yml` (keep `workflow_dispatch` as a fallback) so the two do not both run.

## Everyday commands
| Task | Command |
|---|---|
| Update to the latest main | `cd /opt/jobcopilot && sudo bash deploy/oracle/update.sh` |
| Last collect report | `cat /srv/jobcopilot/data/collect_report.txt` |
| Next scheduled runs | `systemctl list-timers 'jobcopilot-*'` |
| Site logs | `cd /opt/jobcopilot && sudo docker compose logs --tail 100 site` |
| Copy your labels back into the repo | `scp ubuntu@<vps-ip>:/srv/jobcopilot/state/eval_labels.csv config/eval_labels.csv` on your laptop, then commit |
| Restore a backup | `sudo tar -xzf /srv/jobcopilot/backups/jobcopilot-YYYYMMDD.tar.gz -C /srv/jobcopilot` |

## Where things live
| Path | Written by | Contents | Backed up |
|---|---|---|---|
| `/srv/jobcopilot/data/` | collector | registry state, working jobs file, site file, run health, report | `companies.csv` only (the rest is rebuilt) |
| `/srv/jobcopilot/cache/` | collector | embedding model, ESCO, embedding and enrichment caches | no (rebuilt) |
| `/srv/jobcopilot/state/` | site | `events.jsonl` (your decisions), `eval_labels.csv` (your labels) | yes, daily, 30 days |
| `/srv/jobcopilot/.env` | you | login and keys | no: keep your own copy |

## Verify (how slice 5.1 was tested, 3 Nov 2026)
The image was built and run in a cloud session: the site served the real published data (3,000 jobs)
with 401 without login and 200 with it; a label and a Save went to `state/`; `deploy/collect.sh` ran twice
on three live boards plus the six keyless feeds (first run 482 s including the one-time downloads, peak
2.5 GB; second run 25 s, 1,190 of 1,222 jobs from the enrichment cache, registry state carried over).
Not tested there: systemd and `install.sh` (no systemd in the container), ARM, and a full-registry run on
the VPS. Check those on the first install with step 5.
