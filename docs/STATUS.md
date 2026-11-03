# Job Copilot: status and go-live checklist (3 Nov 2026)

## Works today (verified)
| Part | Evidence |
|---|---|
| Registry of employer job boards | 21,552 boards on 13 ATSs (Greenhouse 4,839, Ashby 3,382, Workday 2,484, Personio 2,402, BambooHR 2,114, Teamtailor 1,957, Recruitee 1,745, SmartRecruiters 1,127, Rippling 960, Workable 411, Lever 61, Pinpoint 39, Breezy 31), every board verified live before it was added |
| Feeds | 6 keyless feeds (Remotive, Himalayas, Jobicy, Arbeitnow, RemoteOK, Sweden JobTech); 3 keyed feeds ready, waiting for keys (Adzuna, Reed, France Travail) |
| Daily pipeline | collect, enrich, visa rules, S0 filter, pre-rank, local-embedding S1, site file. GitHub Actions runs succeeded on 1 and 2 Nov (31-39 min) |
| Closed jobs | dropped when a successful board read no longer lists them; feed jobs after 7 days; never on a failed read |
| Website | Today page (Apply / Save / Skip with reason), label mode, login, health check |
| Oracle deployment | image built and run in a cloud session; collector and site tested on live data; one-click deploy workflow |
| Tests | 675 offline tests pass |

## Use it now, without the VPS
GitHub Actions already collects every day and publishes the site file to the `data` branch. After #39 is
merged, those daily runs read all 21,552 boards. On your own computer, from the repository folder:

```bash
pip install -e ".[site]"
```
```bash
git fetch origin data && git worktree add --detach ../jc-data origin/data
```
```bash
python -m jobcopilot serve --local-no-login --data-dir ../jc-data/data
```
Open http://localhost:8000 (Today) and http://localhost:8000/label (label mode). Labels go straight into
`config/eval_labels.csv` and decisions into `events.jsonl` in the repository folder; commit the labels when
you want them saved. For a newer day's data, stop the server and run
`git fetch origin data && git -C ../jc-data checkout --detach origin/data`, then start it again.
Verified in a cloud session on 3 Nov 2026: both pages answered 200 with the published 3,000 jobs. The
`site` extra is required (without it: "No module named 'uvicorn'").

## Go live on the VPS (Tejas, when access is back)
1. Merge pull request #39 (the deploy workflow only appears in the Actions tab after the merge).
2. Repository secrets (Settings, Secrets and variables, Actions): `VPS_HOST`, `VPS_USER`, `VPS_SSH_KEY` (same values as in AI-paper-trading-agent) and `JOBCOPILOT_SITE_PASSWORD` (letters and digits only).
3. Actions, deploy-oracle, Run workflow, tick "Start a collect run".
4. Open the site through a tunnel: `ssh -L 8000:127.0.0.1:8000 ubuntu@<vps>`, then http://localhost:8000 and /label.
5. When the first VPS collect has finished (`cat /srv/jobcopilot/data/collect_report.txt`), delete the `schedule:` block in `.github/workflows/collect.yml`.
6. Optional: keys for Adzuna, Reed and France Travail in `/srv/jobcopilot/.env`; a hostname through the existing Nginx and Cloudflare (`docs/ORACLE_DEPLOY.md` step 4).

## Decided
- SmartRecruiters: keep the API adapter (ARCHITECTURE section 4 has the fallbacks).
- Name: "Job Copilot" inside the project; a public domain name is chosen later (jobcopilot.com is a
  different, commercial product).

## Waiting on Tejas
- 30 labels in label mode (Phase 3 measures agreement against them).
- Approval of `config/capability_profile.md` (the only file that may go to an AI provider).
- Free AI keys (Groq, Gemini, Cloudflare, OpenRouter) as VPS `.env` values.

## Not built yet, in order of value
1. **Reach plan and referral finder** (dossier, ARCH 7): warm paths first. Referred applicants reach interview at about 40% against about 3% for cold applications (Ashby, 38M applications).
2. **3.1 AI router** (all tests mocked, no keys needed to build), then **3.2 S2 triage** and **3.3 dossier**, which need the labels and keys.
3. **schema.org JobPosting reader**: employers with no public ATS publish this for Google for Jobs; reads any careers system through sitemaps, robots.txt respected.
4. **SAP SuccessFactors** (documented XML feed; many large European employers).
5. **6.1 Application kit** (decisions pending).
