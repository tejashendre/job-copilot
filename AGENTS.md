# AGENTS.md - Job Copilot

On Tejas's machine, `../AGENTS.md` and `~/.claude/CLAUDE.md` also apply. In cloud sessions they do not exist; `CLAUDE.md` restates the rules that matter.

## Start here
1. `CLAUDE.md` holds the session rules and slice protocol. `ARCHITECTURE.md` is the only design document. If code and it disagree, fix one of them in the same change.
2. Read `task.md` and the last `AUDIT_LOG.md` entry before working. One slice at a time.
3. V3 exists only on Tejas's machine (local tag `v3-final`, never pushed). Do not look for it in the repo.

## Project rules
- No title, keyword or identity lists in code. Preferences live in `config/`.
- Soft requirements (years, preferred qualifications, tools) never block a job.
- Never misstate work-authorisation status in any generated answer.
- Nothing is submitted or sent by the system. Drafts only.
- Never send anything from `TJ Career Center/Second Brain/99_PRIVATE/` or `TJ_PRIVATE_VAULT/` to any model or file here.
- No login bypass, no CAPTCHA solving, polite request rates.

## Tool router (load only when the trigger matches)

| Trigger | Tool | Use here |
|---|---|---|
| liveness, portal, browser check | Playwright CLI (`@playwright/cli`, not yet installed) | Check feed jobs are still live; read what a portal asks |
| linkedin, wttj, company discovery | Apify MCP (free $5/month, needs account) | Discover companies only, never store their job copies |
| security, secrets, before publish | Claude Security review | One pass before the repo or site goes online |
| outreach or cover-note style | Humanizer skill | Style pass only after the claim check |
| coding agent without a subscription | Mistral Vibe CLI (open source; Devstral on the free Experiment plan) | Optional alternative coding agent |
| reference only | santifer/career-ops, repomesh/ashby-job-scraper | Repost detection; Common Crawl board discovery |
