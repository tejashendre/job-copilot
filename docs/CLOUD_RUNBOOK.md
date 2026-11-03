# Cloud runbook: building Job Copilot with Claude Code cloud sessions

For Tejas. Every step, in order. Steps marked **(you)** need your own clicks because they
grant permissions on your accounts.

## A. One-time setup

1. **Create the private GitHub repo with clean history.** The local branch `main` is already
   prepared: one commit holding only today's files, with no V3 history. From this folder:
   ```bash
   git checkout main
   gh repo create tejashendre/job-copilot --private --source . --remote origin
   git push -u origin main
   ```
   Push `main` only. Never run `git push --all` or `git push --tags`: branch `master` and tag
   `v3-final` hold the old career documents and must stay on this laptop.
2. **(you) Install the Claude GitHub App** on that one repo: https://github.com/apps/claude,
   "Only select repositories", pick `job-copilot`.
3. **(you) Create the cloud environment** at https://claude.ai/code (environment settings):
   - Name: `job-copilot`
   - Network access: **Full** (the collector calls hundreds of job-board domains; "Trusted" only allows package registries and GitHub)
   - Setup script: **leave empty**. Setup scripts run outside the repo folder, so a project
     install there fails the whole session (seen 12 Oct 2026). The repo installs itself instead,
     through the SessionStart hook in `.claude/settings.json` -> `scripts/install_pkgs.sh`.
   - Environment variables: none yet. Phase 3 adds free API keys as **network secrets** (Pro/Max), so sessions use them without seeing them.

## B. Running one slice

1. Open https://claude.ai/code, or this desktop app with **Cloud** selected. Pick repo `tejashendre/job-copilot` and environment `job-copilot`.
2. Paste this prompt, changing only the slice id:
   ```
   Run slice 1.1 from task.md, following CLAUDE.md exactly. One slice only: build it, test it,
   update task.md and AUDIT_LOG.md, open the pull request, then stop.
   ```
3. Choose a model per the slice's "Model" column in `task.md` (Sonnet for mechanical slices, Opus where marked).
4. When the PR appears: read its body (measured results, anything "Blocked"), check the CI tick is green, then merge. Or ask the local session to review it first.
5. Start a **new** session for the next slice. Never continue a finished session: re-reading its history costs credit.

## C. Watching the credit

- After slice 1.1, check usage at https://claude.ai/settings/usage. That single number tells
  us what a slice costs; we re-plan the rest from it before continuing.
- Cheap slices: adapters, fixtures, config. Expensive: anything that loops on live network
  debugging. If a session starts retrying the same failure, stop it and bring the problem here.

## D. What runs where, after it is built

| Thing | Runs on | Costs |
|---|---|---|
| Building the system (slices) | Claude Code cloud sessions | Plan usage, then extra-usage credit |
| Daily job collection (phase 4) | GitHub Actions now; the Oracle VPS once `docs/ORACLE_DEPLOY.md` is done | Free minutes, then nothing |
| The website (phase 5) | Your Oracle Cloud VPS | Already yours |
| AI matching (phase 3) | Free providers: Groq, Gemini, Cloudflare, OpenRouter (Mistral excluded, ARCH 6) | Free tiers |
