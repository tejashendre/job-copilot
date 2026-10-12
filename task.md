# task.md - Job Copilot V4 build plan

Design: `ARCHITECTURE.md`. Rules for sessions: `CLAUDE.md`. Runbook for Tejas: `docs/CLOUD_RUNBOOK.md`.
One slice per session. Tick it, log it in `AUDIT_LOG.md`, open a PR, stop.
"Model": S = Sonnet 5.5, Medium effort. O = Opus 5.5, High effort. Never Extra/Max unless a slice failed twice.
Choose model and effort BEFORE the first message; switching inside a session re-reads everything and costs more.

## Done
- [x] 0.0 Research, design, V3 removal (tag `v3-final`), clean tree (2026-10-12)
- [x] 0.1 Scaffold: contracts (`jobcopilot/models.py`), config loader, `config/` files, CLI `check-config`, contract tests, CI, CLAUDE.md, runbook (2026-10-12)
- [x] 0.2 Private repo tejashendre/job-copilot created, main pushed, CI green (2026-10-12)

## Phase 1 - Feed (no keys needed)

Parallel waves (independent slices can run at the same time, one cloud session each):
- Wave A, now: 1.2, 1.3, 1.6, 1.7
- Wave B, after A is merged: 1.4, 1.5, 1.8
- Wave C: 1.9

- [x] **1.1 ATS adapters** (S; ARCH 4, 12)
  Build `jobcopilot/collect/ats/` with one function per ATS: `fetch(board) -> list[Job]`, raising `BoardError` on failure (never returning [] for a failed fetch).
  Greenhouse (`boards-api.greenhouse.io/v1/boards/{b}/jobs?content=true`), Lever (`api.lever.co/v0/postings/{b}?mode=json`), Ashby (`api.ashbyhq.com/posting-api/job-board/{b}?includeCompensation=true`), Workable, SmartRecruiters, Recruitee, Personio, Teamtailor.
  Save one small real response per ATS in `tests/fixtures/ats/` (trim to 2 jobs). HTML to plain text, trimmed to `DESCRIPTION_LIMIT`. Map location to ISO country where clear, else "".
  Done when: offline tests pass for all 8; a `live` test fetches one known board per ATS. (2026-10-12)

- [ ] **1.2 Collector runner and freshness** (O; ARCH 3, 4)
  `jobcopilot/collect/runner.py`: read `data/companies.csv`, fetch tier-1 boards every run and a rotating seventh of tier-2, concurrency with per-host limits, retry with backoff, circuit breaker per ATS host.
  Merge with the previous `data/jobs_live.jsonl`: keep `first_seen`, update `last_seen`; a job absent from a **successful** fetch is dropped (closed count recorded); a failed board keeps its jobs. Write `data/jobs_live.jsonl` sorted by id, and `data/run_health.json` (`RunHealth`). Update company stats and tiers.
  Set `Job.company` from the registry's `Company.name` (Lever and Ashby return no company name).
  CLI: `jobcopilot collect`. Done when: tests prove (a) a vanished job disappears, (b) a failed board keeps its jobs, (c) a timeout is never read as an empty board.

- [ ] **1.3 Registry seed** (S; ARCH 4)
  `jobcopilot/registry/`: build `data/companies.csv` (`Company` fields) from: yc-oss (`https://yc-oss.github.io/api/companies/all.json`, resolve each website to an ATS board by probing the 8 APIs), plus a starter list in `config/seed_boards.csv` (create it with the boards from V3's verified France list: ashby pennylane, qonto, alan, swan, lago, backmarket; greenhouse doctolib, sumup, mirakl, dataiku, ivalua, datadog; lever malt, swile, ledger, pigment, blablacar; smartrecruiters Lesaffre, devoteam; ashby mistral.ai).
  Every board verified live before it is written. CLI: `jobcopilot registry`. Done when: counts by ATS and found_via are printed and logged.

- [ ] **1.4 Common Crawl discovery** (O; ARCH 4)
  Query the Common Crawl CDX index for each ATS host pattern (e.g. `job-boards.greenhouse.io/*`, `boards.greenhouse.io/*`, `jobs.lever.co/*`, `jobs.ashbyhq.com/*`, `apply.workable.com/*`, `jobs.smartrecruiters.com/*`, `*.recruitee.com`, `*.jobs.personio.de`, `*.teamtailor.com`). Extract board tokens, dedupe against the registry, verify live, add with `found_via=commoncrawl`. Polite paging; resumable.
  Done when: the registry size per ATS is measured and logged in AUDIT_LOG (this is the "how much of the market can we read" number).

- [ ] **1.5 Sponsor registers** (S; ARCH 5)
  Load the UK register of licensed sponsors (GOV.UK CSV) and the Dutch IND public register; fuzzy-match to registry names; set `sponsor_uk` / `sponsor_nl`; unmatched sponsor names become discovery candidates (resolve to ATS, verify, add with `found_via=uk_register|nl_register`).
  Done when: match counts logged; a test covers the name matcher.

- [ ] **1.6 Keyless feeds** (S; ARCH 4)
  `jobcopilot/collect/feeds/`: Sweden JobTech, Himalayas, Remotive, Jobicy, Arbeitnow, RemoteOK as `ats="feed"`. Respect each feed's rate and attribution rules (keep source URL). 7-day expiry from `preferences.yaml`. Fixtures + offline tests.

- [ ] **1.7 Enrichment** (S; ARCH 6 S0 inputs)
  `jobcopilot/enrich/`: language of the posting (`langdetect`), seniority from title, location to ISO country beyond the adapters' country-name map (city-only locations such as "Paris" or "Dublin", native names such as "Deutschland", and the European codes the map lacks: AL, AD, BA, LI, MC, MD, ME, MK, RS, SM, UA, XK), salary parse and normalise to EUR/year (monthly vs annual), refetch descriptions where the list endpoint has none (SmartRecruiters), `years_asked`, `languages_required` with level, repost detection, ESCO skill mapping (download the ESCO CSV once into `tests/fixtures` or a cache dir, match skill labels in English; pin the ESCO version). Pure functions, table-driven tests including French, German and Spanish postings.

- [ ] **1.8 Visa engine layers 1-3** (O; ARCH 5)
  `jobcopilot/visa/`: route and threshold from `config/visa_rules.yaml` (stale after 90 days), employer licence from the registry flags, posting-text signals (positive and negative phrases, quoted). Output `visa` OPEN/CHECK/CLOSED and `visa_reason`. Never CLOSED on missing salary alone.

- [ ] **1.9 S0 rules and S1 scoring** (O; ARCH 6)
  `jobcopilot/match/`: S0 applies only `hard_exclusions` and markets from `preferences.yaml`, recording `s0_reason`. S1 ranks by local embeddings (`fastembed`) of title + duties against `config/capability_profile.md`, plus freshness. A test must prove a job asking "5+ years" or "STEM degree" is never dropped.
  Done when: one full run on the real registry writes ranked `jobs_live.jsonl`; counts per stage logged.

## Phase 2 - Website (local first)

- [ ] **2.1 Today page** (S; ARCH 3, 11)
  `jobcopilot/site/`: FastAPI + Jinja, server-rendered, no JS framework. Today = new since last visit, visa OPEN first, then S1 score. Apply / Save / Skip(reason) append to `events.jsonl` (path from env). Basic auth from env. `jobcopilot serve`.
- [ ] **2.2 Logger views** (S; ARCH 10)
  Pipeline, Gaps (from `years_asked`, `languages_required`, missing skills now; from S2 maps later), What-works, Market Fit Map (weekly aggregate by ESCO occupation or title family x visa).

## Phase 3 - AI (needs: free API keys as network secrets; 30 labels in `config/eval_labels.csv`; Tejas approves `capability_profile.md`)

- [ ] **3.1 AI router** (O; ARCH 7) Providers Groq, Gemini, Mistral, Cloudflare, OpenRouter behind one interface; per-provider daily quota ledger; failover; batching; JSON schema validation; cache by job hash. All tests mocked.
- [ ] **3.2 S2 triage + evaluation harness** (O) Requirement map per job (PROVEN / TRANSFERABLE / BRIDGEABLE / HARD-MISSING). Harness scores agreement with `eval_labels.csv`; no soft-requirement block allowed.
- [ ] **3.3 S3 dossier + form pre-read** (O) Fit map, three value-pitch options + question version, reach plan; Greenhouse `?questions=true` (verified working) and other ATS form reads; knockout detection into the visa verdict.

## Phase 4 - Automation
- [ ] **4.1** (S) `.github/workflows/collect.yml`: twice daily, runs collect + enrich + visa + match, commits `data/` to the `data` branch only. Security pass (Claude Security review) before enabling.

## Phase 5 - Oracle website
- [ ] **5.1** (S) Dockerfile and compose service for the site; pulls the `data` branch on a schedule; backs `events.jsonl` up daily; deploy notes in `docs/`. Needs: VPS access details from Tejas.

## Phase 6 - Applications
- [ ] **6.1** Application kit, follow-up reminders, Telegram (decisions pending).
