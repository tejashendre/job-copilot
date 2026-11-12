# Oracle VPS: run Job Copilot by itself

After this, the VPS collects jobs every day at 05:17 UTC, drops jobs whose board no longer lists them
(feed jobs after 7 days), publishes the ranked site file, serves the Today and Label pages behind your
login, and backs up your decisions and labels every night. GitHub Actions is then no longer needed for
collection.

## The server (from tejashendre/AI-paper-trading-agent, 3 Nov 2026)
The same Oracle VPS already runs the trading agent: Ubuntu, user `ubuntu`, Docker Compose, Nginx with
Cloudflare on ports 80/443, the dashboard on port 3000, about 37 GB disk free. Job Copilot uses port 8000
on 127.0.0.1, its own folders (`/opt/jobcopilot`, `/srv/jobcopilot`) and a lower CPU share than the default,
so a collect run never slows the trading bot. RAM is not written down anywhere: `install.sh` warns below
6 GB (a full collect peaked at 3.1 GB on 27 Oct 2026).

## 1. One-click deploy (recommended)
1. In GitHub, open tejashendre/job-copilot, Settings, Secrets and variables, Actions, and add the three
   secrets the trading agent already has: `VPS_HOST`, `VPS_USER`, `VPS_SSH_KEY` (same values), plus
   `JOBCOPILOT_SITE_PASSWORD`: a long password of letters and digits only, for the website login.
2. Actions tab, **deploy-oracle**, Run workflow. Tick "Start a collect run" the first time.

The workflow clones or updates `/opt/jobcopilot`, runs `deploy/oracle/install.sh` (safe to run again: it
never overwrites `.env`, data, cache or state), restarts the site and checks `/healthz`. It runs only
when you press the button. The password secret is written to the VPS `.env` only while it is empty there;
step 3 is needed only for the optional feed keys.

## 2. Manual install (alternative)
Docker is already on the VPS. Over SSH (the repository is private: use a fine-grained read-only token as
the git password):
```bash
sudo git clone https://github.com/tejashendre/job-copilot.git /opt/jobcopilot
```
```bash
cd /opt/jobcopilot && sudo bash deploy/oracle/install.sh
```
The script creates `/srv/jobcopilot/` (data, cache, state, backups), copies the repo's labels to
`state/eval_labels.csv`, copies `.env.example` to `/srv/jobcopilot/.env` (mode 600) if it does not exist,
builds the image, and enables three systemd units: the site, the daily collect timer and the daily backup
timer.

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

To open it at your own hostname:
1. In Cloudflare, add a DNS record for the hostname (for example `jobs.<your domain>`): type A, the VPS IP,
   proxied (orange cloud), the same as the trading dashboard's record.
2. In GitHub, Settings, Secrets and variables, Actions, Variables: add `JOBCOPILOT_HOSTNAME` with that
   hostname (or type it in the workflow's "hostname" box), then run **deploy-oracle** again.

The workflow runs `deploy/oracle/nginx.sh <hostname>`, which writes the Nginx site for ports 80 and 443,
reusing the certificate the dashboard's Nginx site already uses, then checks the site through Nginx. Port
443 matters: with Cloudflare SSL mode Full or Full (strict), Cloudflare connects on 443, and a site on
port 80 only is never reached (Nginx answers with the dashboard's 443 server instead). By hand on the VPS:
```bash
cd /opt/jobcopilot && sudo bash deploy/oracle/nginx.sh jobs.<your domain>
```
If the script says it found no certificate, either set Cloudflare SSL mode to Flexible for the zone, or
create a Cloudflare origin certificate (SSL/TLS, Origin Server), save it on the VPS, reference it from an
Nginx site and run the script again. Cloudflare error 521 means Nginx is not reachable on that port, 522 a
firewall timeout (Oracle security list or iptables), 526 an invalid certificate in Full (strict) mode.

The site keeps its own login. Use a hostname other than "jobcopilot": a commercial product of that name exists.

## 5. First collect, then switch off the Actions schedule
Skip the first command if the deploy workflow already started it.
```bash
sudo systemctl start jobcopilot-collect.service
```
```bash
journalctl -fu jobcopilot-collect
```
The first run downloads ESCO and the embedding model and reads every tier-1 board, so it is the slowest.
The GitHub `collect` workflow no longer has a schedule; it is the fallback that `sync-oracle` starts.

## GitHub and the VPS: who does what
The VPS cannot push to GitHub (it holds no GitHub credential), so GitHub pulls. The workflow
`.github/workflows/sync-oracle.yml` runs at 09:47, 15:47 and 21:47 UTC (about 1 Actions minute each) and,
over SSH with the deploy secrets:
- copies `state/eval_labels.csv` and `state/events.jsonl` to the `state` branch, with `vps_status.txt`
  (the output of `deploy/oracle/status.sh`: units, timers, site and Nginx answers, last collect report);
- copies the VPS's `data/` (site file, run health, report, registry state) to the `data` branch when the
  VPS run is newer than the one on the branch;
- starts the GitHub `collect` workflow when no collect has finished for 30 hours. That workflow has no
  schedule of its own any more: one run takes about 105 minutes (11 Nov 2026), so a daily schedule would
  use more than the free 2,000 minutes a month.
`.env` never leaves the VPS. A red sync-oracle run means GitHub could not reach the VPS over SSH.
In a cloud session, read the labels with `git fetch origin state && git show FETCH_HEAD:eval_labels.csv`.
`jobcopilot eval-triage` reads the labels file the site writes (`JOBCOPILOT_LABELS_PATH`), so on the VPS
it scores against the labels made on the site.

## Everyday commands
| Task | Command |
|---|---|
| Update to the latest main | `cd /opt/jobcopilot && sudo bash deploy/oracle/update.sh` |
| Last collect report | `cat /srv/jobcopilot/data/collect_report.txt` |
| Next scheduled runs | `systemctl list-timers 'jobcopilot-*'` |
| Site logs | `cd /opt/jobcopilot && sudo docker compose logs --tail 100 site` |
| See your labels, decisions and the server's health in GitHub | Nothing to do: `sync-oracle` copies them to the `state` branch three times a day (Actions, sync-oracle, Run workflow for now) |
| Server health by hand | `cd /opt/jobcopilot && sudo bash deploy/oracle/status.sh` (read-only) |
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
Not tested there: systemd, `install.sh`, the deploy workflow (needs the VPS secrets), ARM, and a
full-registry run on the VPS. The first deploy-oracle run and step 5 check them.
