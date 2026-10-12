# LEARNINGS.md - Job Copilot

- Every job board (Built In, LinkedIn, WTTJ, aggregators) is a copy of the employer ATS. Copies go stale; use boards to discover companies, read jobs only from the ATS. (2026-10-12)
- Built In has no public API or RSS; sampled listing was "Reposted One Month Ago". (2026-10-12)
- Supabase free projects pause after 7 days idle; projects must add explicit PostgREST grants (change effective 30 Oct 2026 for existing free projects). (2026-10-12)
- The live SQLite database was not at the path config.py expects; DATABASE_URL in .env (not read) may point elsewhere. (2026-10-12)
- The OS tailoring framework is already identity-free: narrative (INVEST/SOLVE/BRIDGE) and class (CLEAN/EVIDENCE/STRETCH/BLOCKED/FUTURE) are chosen per job. Use it as the matcher instead of title lists. (2026-10-12)
- Two RESUME_TAILORING_SYSTEM.md copies differ: Auto LAtex copy (48 KB, 24 Sep) is stale; canonical is CAREER_OS_MODULES (25 KB, 12 Oct). (2026-10-12)
- Common Crawl CDX over ATS hosts is the scalable way to discover company boards; yc-oss gives ~5,700 YC companies as static JSON. (2026-10-12)
- Gemini 3.x Flash free tier is about 20 requests/day (Oct 2026, measured, unpublished by Google); Flash-Lite about 500. Never design a pipeline that needs Flash per job. (2026-10-12)
- Separate targeting (generous: soft requirements become bridge plans) from claims (strict, truthful). Mixing them is why old systems talked Tejas out of good roles. (2026-10-12)
- Greenhouse public API returns the application form with ?questions=true; knockout questions (work authorisation) can be detected before applying. Verified on Datadog, 2026-10-12.
- Windows scheduled task JobCopilot-DailyShortlist runs the old system; disable before moving files. (2026-10-12)
- Oracle VPS already runs Docker Compose (paper-trading agent) and n8n with a custom domain; the job website becomes one more container there. (2026-10-12)
- Mistral Vibe CLI is open source; Devstral 2 is free only on the Experiment plan (trains on data; Tejas accepts this). (2026-10-12)
- YAML 1.1 (PyYAML) parses bare NO/ON/OFF/YES as booleans: Norway "NO" became False and a key named `off` became False. Quote codes; guard with a test. (2026-10-12)
- Cloud sessions do not see ~/.claude/CLAUDE.md; owner rules must be restated in the repo CLAUDE.md. (2026-10-12)
