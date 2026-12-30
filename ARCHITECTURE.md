# Job Copilot - Architecture

**Version 4.0. The only architecture document.** Slice numbers and dates refer to the private repository this
copy was made from.

## 0. Purpose

Every open job worth the owner's attention, from all of Europe and the English-speaking
markets where a work permit is realistic, lands in one job system on a private website
(hosted on an Oracle Cloud VPS). Each job arrives with a visa verdict, a
point-by-point fit map and a plan to reach the people who hire. Old jobs disappear
by themselves. Tailored applications come later, on top of the same data.

## 1. Principles

1. The employer's own ATS is the truth; every other board only tells us a company exists.
2. **Targeting is generous, claims are strict.** Only legal, language and licence
   barriers block. Years of experience, preferred qualifications and tools never block.
3. AI only where nothing cheaper works; never depend on one provider.
4. Everything the system decides is logged and explainable.
5. The system drafts; the owner sends. No auto-apply, no auto-message.
6. Personal data lives in `config/`, never in code.

## 2. Module map (no overlaps, nothing missing)

| # | Module | Owns |
|---|---|---|
| M1 | Registry | Which employers exist and where their job boards are |
| M2 | Collection | Reading jobs, freshness, expiry, run health |
| M3 | Enrichment | Language, seniority, salary, requirements, ESCO skills, ghost-job signals, company facts. Zero AI |
| M4 | Visa | Route and salary per country, employer licence, posting signals, form knockout questions, truthful answer strategy |
| M5 | Matching | Stages S0 to S3 |
| M6 | AI router | Which free model answers which call; quotas; failover |
| M7 | Dossier | Point-by-point fit map, value pitch options, reach plan |
| M8 | Application kit | Form answers, CV and cover note (later stage) |
| M9 | Reach | People, warm paths, follow-up cadence |
| M10 | Logger | Event log; Pipeline, Gaps, What-works, Market Fit Map |
| M11 | Website | The job system on the owner's site: Today page, actions, views |
| M12 | Operations | Schedules, hosting, secrets, monitoring |
| M13 | Governance | Claims, privacy, terms of service, human approval |
| M14 | Shortlist | Europe reading list. Desired work (config/target_profile.yaml), eligibility from the owner's own facts with a stated cautious assumption for unknown markets (config/eligibility.yaml), and, by the owner's choice of 8 Dec 2026 (`apply_when_posting_silent: true`), a job in a market where the owner needs sponsorship whose posting says nothing about visas is classed like any other (eligibility `sponsor_ask`: APPLY NOW on fit, with the question to ask the employer about sponsorship); a posting the visa engine quotes as ruling sponsorship out stays REVIEW, and an assumed status never gives APPLY NOW; a form knockout question blocks APPLY NOW only where no right-to-work answer is recorded, class (APPLY NOW, REVIEW / CLARIFY, TECHNICAL STRETCH, SKIP), interview pick by evidence type (config/portfolio.yaml). Rules only, no AI call, no cap. The view holds jobs in a Europe market plus remote roles with no country whose location names an accepted region or no place. Pages `/shortlist` (I applied / Save / Skip, dossier and S2 where they exist, visa-rule staleness warning) and `/applied` (follow-up days, reminder only). `jobcopilot shortlist` writes data/shortlist_europe.md; `jobcopilot eval-shortlist` counts the shortlist against the latest label per job (apply and maybe relevant, no not relevant), always with the sample size. The publish step scores every Europe-view job on desired work and keeps the best `site.max_jobs_europe` next to the global `site.max_jobs`, so a job ranked low by S1 can still reach the shortlist. Apply queue (`shortlist/queue.py`, `jobcopilot apply-queue`): every `sync-oracle` run (rebuilt each time, so decisions on the site show within one sync) and the GitHub collect write to the `data` branch, for a chat assistant to read from GitHub without the VPS: data/apply_queue.md (1. the best `--top` jobs outside India, default 150; 2. India APPLY NOW), data/apply_queue_abroad.md (every APPLY NOW and REVIEW job outside India), data/apply_queue_review.md (India REVIEW), data/apply_queue_<cc>.md for each market in `preferences.yaml apply_queue.separate_markets` (owner, 9 Dec 2026: US, very hard under today's visa policy; its jobs leave the main list and get section 3, still collected and scored) and data/apply_queue.json. data/apply_today.md (30 Dec 2026) is the short list to start from, one file small enough to attach: the best `apply_queue.today_top` (10) jobs in Europe and the same in India, whole postings inside, target titles first, at most 3 years asked, not coding-heavy, two per employer, none of `apply_queue.applied_employers` (`queue.today_jobs`). The queue reads years, coding and visa refusals again from the whole posting where it has one. Slice Q.3: every job in apply_queue.md and every APPLY NOW job also gets data/jd/<id>.md, its queue lines plus the whole posting, which the sync reads once from the employer's own board (`shortlist/fulltext.py`, `apply-queue --fetch-texts`: Greenhouse and Lever per job, Ashby and Recruitee per board, SmartRecruiters, Workday, BambooHR and Rippling through the refetch; at most 12,000 characters, 240 s per run, stop after 5 failures in a row, a failed read tried again the next day) and keeps in data/job_texts.jsonl on the data branch; a job on another board keeps the published 1,500 characters and its file says it was cut (9 Dec 2026: 540 files, 441 postings read, median 5,480 characters, 95 still cut). Each queue entry links its file (`apply_queue.description_url`), and the site serves it at `/apply-queue/jd/<id>.md`. Slice Q.4: a job whose own board answers 404 or 410, or whose board read whole no longer lists it, is marked closed in data/job_texts.jsonl (kept while the job is still published) and left out of every queue list, so the next job moves up; a slow or failing board is not a closing. APPLY NOW jobs come first in each list. Outside India the owner applies wherever the profile fits, so REVIEW jobs with no visa route in the posting are listed too, marked "sponsorship to ask"; order is early-career, unstated, senior, then the desired-work score, a visa route breaking a tie. The queue does not change classes; nothing becomes APPLY NOW on an assumed status. Applied, skipped and labelled-no jobs are left out. Each job shows its fit: the desired-work score as a percentage with a colour (`rules.fit`: green from `thresholds.strong_match`, yellow from `apply_match`, orange from `review_min`, red below), also on `/shortlist`. The site serves the three Markdown files, built from its live data and decisions, at `/apply-queue/<file>` behind the login. It holds posting facts, rule inferences and, per job, the owner's right-to-work sentence for that market (`rules.work_answer`, the same sentences as the application pack, from a status recorded in config/eligibility.yaml; owner's request, 8 Dec 2026; an assumed status is never written as an answer; a remote role with no country gets both recorded answers), never config/portfolio.yaml names |
| M16 | Market coverage | Every live S0-pass job in every market gets `Job.fit_score` (the M14 desired-work score; 0 for a title the shortlist skips) in the final pass of `pipeline.collect`. The publish step adds the fit list (`site.max_jobs_fit`, best fit in any market), the Europe reserve and the India reserve (`site.max_jobs_india`, slice T.4) to the global list, so each market view (`/shortlist?market=europe|india|remote|english|all`, `jobcopilot shortlist --market`) is a filter over one published file. The India view holds jobs whose stored country is in `markets.india` or, with no country, whose location names India (shared parser, then the country name as a whole word, so "Indianapolis" is not India). Before T.4 an India job was in no view, and the file of 18 Nov 2026 held 10 India jobs of 7,823. Employer watchlist (`shortlist/watchlist.py`, data/watchlist.json): a board with a live job at or above the APPLY NOW line is remembered, and the best `watchlist.max_boards` are read every run like tier 1. `/market` shows employers, title families (`title_family`, for reading only, never a filter) and places. Rows are reordered inside a class by what the owner's decisions and labels teach (`match/learn.py`); nothing is shown or hidden by it. The digest lists a new role at a watched employer first |
| M17 | Job families | One primary family per vacancy among nine (F1 AI deployment and forward-deployed, F2 software solutions and implementation, F3 strategy and transformation consulting, F4 business operations, F5 product operations and analysis, F6 partner, commercial and revenue operations, F7 BI and data analytics, F8 market, company and investment research, F9 project, programme and change delivery), or REVIEW, NONE or OUT with a reason (`match/families.py`, `config/role_families.yaml`). Slice F.1: `jobcopilot families` writes data/families_shadow.md and .json and data/family_review_sample.csv and changes nothing else. Slice F.2: the collect keeps family jobs from self-pruning and publishes a reserve per family. See section 6, Job families |
| M17 | Live operations | What runs where. Oracle VPS (no cost limit): the daily collect, the site, the daily backup, and the watchdog (`deploy/oracle/watch.sh`, every 15 minutes): the site is recreated after two missed health checks, a collect is started when none finished for 30 hours (at most twice a day), and each repair is reported on Telegram. GitHub (2,000 free Actions minutes a month): tests on pull requests (a newer push cancels the older run), the manual deploy, and `sync-oracle` six times a day (GitHub starts only some scheduled runs, hours late), about two minutes each, which copies status, labels, decisions and published data to the `state` and `data` branches. Labels and decisions are append-only: a copy from the VPS shorter than the one on the `state` branch is refused and the branch copy kept. The GitHub collect (about 105 minutes) starts only when the published data is 72 hours old and no GitHub collect was started in that window. The deploy remembers the public hostname on the VPS (`/srv/jobcopilot/hostname`) and checks the Nginx route on every later deploy; a config that fails `nginx -t` is disabled again |
| M15 | Notify | `jobcopilot notify`: the daily digest (with the follow-ups due today from `apply/followup.py`, the same rows as `/applied`; a "Run health" line from `data/run_health.json` when the last collect left no record, finished over 30 hours ago, had a feed fail, or had an ATS with at least 10 failed boards outnumbering those read; starting values) and a failed-run alert to the owner's own Telegram chat (preferences notify.telegram, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID). Never to anyone else; a failed send never fails a run |

## 3. Data flow

```
 GitHub Actions (twice daily, free)                 Oracle VPS (Docker Compose)
 ---------------------------------                  ---------------------------
 M1 registry  -> data/companies.csv                 M11 website  (custom domain, login)
 M2 collect   -> M3 enrich -> M4 visa                 pulls the `data` branch on a schedule
 M5 S0,S1 (no AI) -> M6 S2 triage -> S3 dossiers      writes decisions to events.jsonl
            -> data/jobs_live.jsonl (working file)    backs events.jsonl up daily
            -> data/site_jobs.jsonl (published)     n8n: glue only (reminders, Telegram later)
            -> data/run_health.json
 jobs_live.jsonl.gz -> Actions cache (restored at the start of the next run, never in git;
   streamed, never loaded whole: section 12)
 force-push one orphan commit to the `data` branch: companies.csv, site_jobs.jsonl,
   run_health.json, collect_report.txt (no history growth; `main` history stays code-only)
```

Single-writer rule: the collector alone writes jobs; the website alone writes decisions.
They never edit the same file.

The collector reads the website's labels and decisions (read-only) to learn the ranking (section 6); the
website reads the collector's `s2.jsonl` and `dossiers.jsonl` (read-only) to show them.

**Since 12 Nov 2026 the collector that runs every day is the one on the VPS** (slice 5.1: systemd timer,
05:17 UTC, the same pipeline, working file and caches on the VPS volume). The left column above is now the
fallback. The VPS holds no GitHub credential, so GitHub pulls: `sync-oracle.yml` (09:47, 15:47, 21:47 UTC)
copies the VPS's `state/` (labels, decisions, a read-only health report) to the `state` branch and its
`data/` to the `data` branch when that run is newer, and starts the GitHub `collect` workflow only when no
collect has finished for 30 hours. Whether the VPS collect succeeds daily is not measured yet: the first
`vps_status.txt` on the `state` branch will show it.

## 4. Coverage (M1, M2)

| Layer | Sources | Role |
|---|---|---|
| A. Employer ATS | Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Recruitee, Personio, Teamtailor, Workday, Pinpoint, BambooHR, Breezy, Rippling | Truth. Closed jobs vanish from the payload |
| B. Official feeds | Sweden JobTech, Norway NAV, France Travail, UK Reed, Adzuna (19 countries), Germany Arbeitsagentur (unofficial endpoint), Canada Job Bank (monthly), Himalayas, Remotive, Jobicy, Arbeitnow, RemoteOK | Employers without a public ATS |

Norway NAV (`feeds/nav_no.py`): the feed is a forward-only change log since June 2023, 1,000 entries a page, no backward link. The first run starts at the newest page (`?last=true`); every run saves where it stopped in `data/nav_no_cursor.txt` and the next run reads forward from there. NAV rotates the public token; on HTTP 401 the adapter reads the current one from `/api/publicToken` and retries once (the stored `NAV_FEED_TOKEN` went stale around 16 Nov 2026). Live entries wrap the ad in `ad_content`; `contactList` is never read.
| C. Discovery | Common Crawl index of ATS hosts, yc-oss (~5,700 YC companies), UK sponsor register (~126,000), Dutch IND register, Built In / Station F / WTTJ / LinkedIn (via Apify free credit) as hints | Adds companies to M1, never jobs |

Country priority: all of Europe; then English-speaking markets with realistic work
routes (UK, Ireland, Canada, Australia, New Zealand, US, Singapore); then India (switched on 18 Nov 2026).

Robustness: tiered reading (tier 1 every run, the rest in a weekly rotation, so a run reads
tier 1 plus a seventh of the rest). Tiers move with results: after S1, tier 1 is the boards whose
best S1 score (live S0-pass jobs) is in the top quarter, capped at `freshness.max_tier1_boards`
(1,500); a board with no S0 pass for `board_demote_after_days` drops to tier 2. Due boards are
ordered round-robin across hosts; per-host concurrency limits, per-host pacing (Recruitee 1
request/s, `HOST_PACE_SECONDS`), backoff and circuit breakers (run health names why each opened); a
run-health file naming every failure; **absent = gone only after a successful fetch**;
board jobs not confirmed by a successful read for 8 days are closed (`board_job_unverified_days`; covers the weekly tier-2 rotation and boards that always fail, such as Workable from cloud IPs); feed jobs expire after 7 days unless seen again and are liveness-checked with
Playwright CLI; dedupe on company + normalised title + city.

Workday (slice W.1, 3 Nov 2026): the public job search the career site itself calls,
`POST /wday/cxs/{tenant}/{site}/jobs` (20 a page, `total` on page 1 only, at most 2,000 per search),
found by watching the site's network calls in a browser. Board token `tenant.wdN/Site`; the list has no
text, so S0-pass jobs get their description from the posting endpoint in the refetch stage, like
SmartRecruiters. Discovery: Common Crawl `*.myworkdayjobs.com`; verification reads one page only. One
crawl gave 2,948 tokens; 27 of a first 40 verified live with jobs. Boards above 2,000 jobs are read up to
2,000, so a job beyond that ceiling can be closed early. The circuit breaker is kept per tenant
(`workday:{tenant}.{wdN}`), while concurrency and pacing stay per ATS: with one shared `workday` breaker, a few
429s from wd1 tenants skipped 471 of the run's Workday boards on 18 Nov 2026, and no Workday board was read
successfully on 17 or 18 Nov (2,484 boards in the registry). The collector spaces Workday request starts
at least one second apart across tenants, including first pages, later pages and retries. Description
refetches use the same pacing in their own stage. A 429 pauses all Workday workers in that stage for
the capped Retry-After or five seconds by default. Workday board requests stop starting after 90 minutes
of collection. Deferred boards keep their previous jobs under the normal freshness policy and count as
skipped. The starting board rotates daily. Other providers use their own limits.
A page answered HTTP 429 is asked again in place
(waits 5 s then 15 s, or the server's Retry-After in seconds, capped at 60 s; starting values), so the pages
already read are kept instead of the runner restarting the board from page 0; a 429 that never clears is
still a retryable board error, never an empty board: it counts toward the tenant's breaker, and the runner
does not read the board again (`BoardError.retry_board`), so one throttled board costs at most 3 asks of a page. Workday is used mostly by large employers
(above 40% of the Fortune 500 per Jobscan), the group most likely to hold a sponsor licence.
Country: the first location segment when it is a country ("Netherlands, Remote"), else the shared location
parser for "City, XX" (slice T.4): a bare last code read as a country had put 22 of 243 published Workday
jobs in the wrong country on 18 Nov 2026 ("Lafayette, IN" as India, "Montgomery, AL" as Albania).

More ATSs (slice A.2, 3 Nov 2026), public JSON that each careers page calls, robots.txt checked:
Pinpoint `{board}.pinpointhq.com/postings.json` (full text), Breezy `{board}.breezy.hr/json` (no text
anywhere public), BambooHR `{board}.bamboohr.com/careers/list` and Rippling
`api.rippling.com/platform/api/ats/v1/board/{board}/jobs` (text from their detail endpoints in the
refetch stage). Softgarden was skipped: HTML widgets only. All four are in the Common Crawl patterns.

SmartRecruiters (decided 3 Nov 2026): keep the public Posting API adapter (no login, all 1,127 boards).
`api.smartrecruiters.com/robots.txt` allows only LinkedInBot, so the adapter stays at the shared per-host
limit; if the host starts refusing, the breaker records failures and jobs are kept, never closed early. The
fallbacks, in order: the keyed feeds that republish many of these jobs (Adzuna, Reed, France Travail), then
the public pages at jobs.smartrecruiters.com (no robots.txt; listing pages show the first batch only).

Honest limit: only employers that publish on a public ATS board or an official feed
can be read without a login. The first registry run measures how many that is.

## 5. Visa (M4)

Most postings never mention visas; the real filter is the HR question on the form.
Verified 12 Oct 2026: Greenhouse's public API returns the form (`?questions=true`), and
Datadog's carries a required "Are you legally authorised to work full-time in the
country where this job is based?". The knockout is visible before applying.

| Layer | Output |
|---|---|
| 1. Route math from `config/visa_rules.yaml` (route, threshold, official source, `checked_on`) | Route possible at this salary? |
| 2. Employer licence where required (UK, NL registers) | Licensed / not / not required |
| 3. Posting text signals (positive and negative phrases, quoted) | Signal |
| 4. Form pre-read: knockout present, required, free-text box | KNOCKOUT-RISK |
| 5. Truthful answer + per-country clarification text | Prepared answers |
| 6. Outcomes per company and question type | Feeds What-works |

Verdict: **OPEN**, **CHECK**, **CLOSED**. Strong-fit jobs with a knockout go to "reach
first". Work status is never misstated.

Layers 1-3 (`jobcopilot/visa/`, slice 1.8): each route in the job's country is judged on
salary and licence, the best route wins. CLOSED comes only from a stated salary below a fresh
threshold (`checked_on` within 90 days); a figure under 15,000 EUR/yr is read as a benefit,
not pay. A figure next to "up to", "bis zu", commission, OTE, bonus or variable wording is stored
apart (`salary_variable_eur_year`, `salary_variable_raw`) and never judged, so it cannot make a visa
OPEN (slice 1.14). Missing salary, missing or stale rule, unmatched licence and negative posting text
give CHECK, since the engine does not know the candidate's current permit. Posting phrases
are regular expressions under `signals` in `config/visa_rules.yaml`; matches are quoted in
`visa_reason`.

Layer 2 registers (slice V.1, 9 Dec 2026): before each collect, `jobcopilot sponsors --discover-limit 0`
(deploy/collect.sh, the GitHub collect) reads the GOV.UK register of licensed sponsors (Worker licences, about
125,700 entries, dated in its file name) and the IND public register of recognised sponsors (work, about 13,100
entries with KVK numbers), flags registry employers (`sponsor_uk`, `sponsor_nl`) for the licence check and saves
data/sponsor_registers.json (never committed). Until then no employer was flagged (0 of 21,553 on 9 Dec 2026), so
every UK and NL job read "employer not matched". `registry.sponsors.Registers` looks up a job's own employer name
(feed jobs included) and returns the register's entry as evidence: UK name, town and routes; NL name and KVK;
the source page and dates; strength exact, short name (one word of up to 6 letters: check it is the same
employer) or approximate. A miss is not proof of no licence. The apply queue shows it per job and lists exact
matches first; `/shortlist` shows it with a source link; `sync-oracle` reads the registers fresh for the queue.
A licence shows an employer can sponsor, not that it will for the role: the question stays.

## 6. Matching (M5) and AI router (M6)

```
 S0 rules, 0 tokens       closed, language, visa CLOSED, duplicates, ghost signals
 S0.5 pre-rank, 0 tokens BM25 of title + duties vs capability profile + ESCO skill
                          overlap + freshness, for every S0-pass job (match/prerank.py)
 S1 scoring, 0 tokens     local embeddings vs capability profile + freshness, for the top
                          s1.max_embed_candidates (15,000) by pre-rank only; the rest keep
                          their pre-rank, scaled below the lowest embedded score, so the
                          model decides the top. Ranks; never blocks on soft requirements
 Learned ranking, 0 tok.  labels and Apply / Save / Skip decisions move the score of similar jobs
                          (match/learn.py); ranks only
 S2 triage, cheap LLM     5-10 jobs per call -> requirement map
 S3 dossier, strong LLM   ~30 best jobs/day -> Fit-and-Reach dossier
```

Free capacity (October 2026, community-measured, changes without notice):

| Rung | Provider | Approx. free capacity | Use |
|---|---|---|---|
| 0 | Rules, ESCO, local embeddings | Unlimited | S0, S1 |
| 1 | Groq gpt-oss-120b (Llama models retired; measured 18 Nov 2026) | 1,000 req/day, 8,000 tokens/min | S2 |
| 1 | Gemini Flash-Lite | ~500 req/day | S2 |
| 1 | Cloudflare Workers AI | 10,000 neurons/day | S2 overflow |
| 1 | OpenRouter free models | 50 req/day | S2 overflow |
| 2 | Gemini 3.x Flash | ~20 req/day | S3 |
| 2 | Groq qwen3.8-27b (measured 18 Nov 2026) | 1,000 req/day, 1,000 output tokens/min | S3 |
| 3 | A paid subscription, if the owner chooses one later | - | Application kit |

Router: per-provider daily quota ledger; failover before a limit; batching (4 postings per call, replied as
{"items": [...]} because JSON mode returns an object); a 429 asking for a wait of a minute or less is waited out
with growing waits, a longer one ends the provider for the day; each provider's last failure is printed; send
extracted requirements, not full postings; schema-validated JSON, one retry, then
the next rung; results cached by job hash forever; if all quotas are spent, jobs wait
for the next run. Only the public-safe capability profile is sent to any provider.
No LLM runs on the Oracle VPS itself; the local S1 embedding model does, inside the collector (slice 5.1), and the S2 and S3 steps call the free providers from there (slice 3.3). Mistral is excluded (13 Oct 2026): its terms limit API access to
business customers and forbid individuals using it for personal projects, and the Free plan
shows keys as inactive.

**Bounded work (slice 4.4):** the market grows (185,032 live jobs on 14 Oct 2026, 500,000+ once every
board is read), so the work of a run is bounded by what can reach the site. An S0-dropped job is stored as a
minimal record and is not enriched, judged, checked for visa or embedded again until its board is read; visa
runs on S0-pass jobs only; only the pre-rank's top candidates are embedded. A test with 500,000 synthetic
jobs (`pytest -m scale`, its own CI job) keeps every stage except collect under 10 minutes.

**Learned ranking (slice 4.6, `match/learn.py`):** the collector reads the site's two files (labels and
`events.jsonl`, read-only, so the single-writer rule holds) and adds a signed amount to each S0-pass job's
pre-rank and S1 score. Three signals, all taken from the feedback, none from a list in code: *role* (title
words shared with a liked or a refused example, Jaccard at least `min_title_similarity`; a "no" counts
against the role only when its reason tag is about the role: not my field, cold sales, engineering; a "no"
for language, visa, pay, level or missing skills never lowers similar roles), *company* (the two company
tags) and *seniority* (a title level is lowered by the share of its labelled jobs tagged "too senior", once
`min_level_labels` exist and at least half carry the tag). It never drops a job: a lowered job leaves the
published 3,000 and a board whose best score falls leaves tier 1, so it is read weekly instead of daily.
Weights are design values under `learning:` in preferences.yaml. Measured on the VPS files of 12 Nov 2026
(65 labelled jobs, 1 decision, 3,000 published jobs): 31 refused roles, 11 liked roles, 2 companies avoided,
level penalties senior -0.15 and executive -0.16; 1,053 jobs ranked lower, 44 higher, 32 of the top 50 kept.
The effect on agreement with the labels is not measured (the labels are the training data; a held-out check
needs more "apply" labels than the 3 that exist). A change in labels reaches the ranking at the next collect.

**Purge of old jobs (slice 4.6):** S0 drops a job posted more than `freshness.max_job_age_days` (90) ago,
counted from the posting date or, when the source gives none, from first seen; an unknown age never drops a
job. Like every S0 drop it is kept as a minimal record, so it does not come back as new. A job without a
posting date is judged old only in the pipeline pass (first seen is set in the merge), not when its board is
read, so its board's pass count still includes it.

**Self-pruning (slice V4.8):** at the save, a live S0-pass job is turned into a minimal record with the
reason `low_rank` when it has none of the desired work (`fit_score` 0), was not embedded, and is outside the
best `freshness.keep_ranked` (100000) jobs by pre-rank. Such a job cannot reach the site: the site lists are
the best by S1, by fit and by fit within Europe. A job the owner saved, applied to or labelled apply or maybe is
never pruned. Like every minimal record it is judged afresh when its board is next read, so a change of
profile or preferences reaches it within one rotation. `keep_ranked: 0` turns pruning off. The collect
report counts these under `s0: ... low_rank N`.

**Website speed (slice V4.8):** the site keeps each file it reads (jobs, decisions, labels, sidecars) parsed
in memory until the file changes; a background thread assesses the four market views at start and whenever
the published file changes; pages are sent compressed. The All jobs page (`/`) shows the jobs new since the
last visit, or every undecided job when nothing is new, sorted into the shortlist's kinds of relevance
(`?fit=apply|review|stretch|low|outside`).

**S2 run (slice 3.2, `jobcopilot triage`):** takes the best `--limit` (default 200) S0-pass jobs by
`s1_score` whose visa is not CLOSED, streamed from `jobs_live.jsonl`, and writes sidecar files so the
working file is never rewritten: `data/s2.jsonl` (id, requirement map, verdict) and `data/forms.jsonl`
(id, Greenhouse `?questions=true` questions, knockout flag from `knockout:` patterns in
`config/visa_rules.yaml`; optional questions are never knockouts). `forms.apply_knockout` caps OPEN to
CHECK and leaves CLOSED unchanged. `jobcopilot eval-triage` scores agreement with `config/eval_labels.csv`.

**Soft-requirement guard (18 Nov 2026 follow-up of #59):** the model sometimes marks a soft item as
hard ("6+ years experience" blocked an Asana posting; 5 of 10 fitting labelled jobs were blocked). Before
every verdict, `triage.guard` checks each requirement the model called hard against
`config/triage_rules.yaml`, in this order: `legal` (work authorisation, visa, citizenship, clearance,
licence) is never changed; `preferred` wording makes it soft; `language` is never changed otherwise;
`degree` makes it soft; `years` makes it soft when nothing but filler words is left once the years wording
is removed, and otherwise leaves the named skill hard under `"guard": "review: years"`, where a
HARD-MISSING gives "maybe" (human review), not "no". So a technical gap is a review, not an eligibility
block. A changed item keeps the model's label in `model_kind`; the guard always restarts from it, so its
result depends only on the model's answer and the current rules, and never makes an item harder. A core
skill the model calls hard without these wordings is left to the model. `jobcopilot rescore-triage`
recomputes every stored verdict in `data/s2.jsonl` (no AI call) and prints the verdict changes, agreement,
fitting jobs blocked and false positives before and after, with example ids. It is read-only unless
`--write`, which first copies the file to `s2.jsonl.before-rescore-<UTC time>`.

**Form pre-read and knockouts (slice 3.3):** three ATSs are read. Greenhouse: `?questions=true` per job.
Recruitee: each offer's `open_questions` in the public offers list (one request per board per run; seen in
the saved real response `tests/fixtures/ats/recruitee_bunq.json`); its "infobox" entries are statements,
and one that matches a knockout pattern is shown like a knockout (bunq's says it cannot sponsor visas).
Ashby: one POST per job to the public GraphQL endpoint its job pages use (`ApiJobPosting`, field titles and
`isRequired`; verified 20 Nov 2026, saved real response `tests/fixtures/ats/ashby_form_notion.json`).
No other ATS is read: their public form endpoints are not verified. The S2 run caps the published `site_jobs.jsonl` at once; `pipeline.collect` reads
`data/forms.jsonl` and caps the fresh verdict of each run, and the run report counts the capped jobs.

**S3 run (slice 3.3, `jobcopilot dossier`, `jobcopilot/dossier/build.py`):** for the best `--limit` (30)
live jobs whose S2 verdict is apply or maybe and whose visa is not CLOSED, a rung-2 model drafts the
dossier of section 7 into the sidecar `data/dossiers.jsonl` (fit map, exactly three pitches, the question
version, a reach plan of roles and public places, one proof-of-work idea; follow-up days 5 and 12 are
added by code). Sent to the provider: the capability profile, the posting's title, company and first
2,000 characters, and the S2 requirement map. A draft that mentions work authorisation, a visa, sponsorship,
residence or citizenship anywhere is discarded, so no generated text can misstate that status. Cached by
job text, requirement map and profile; with rung 2 spent the jobs wait. The Today page shows the S2
verdict, the requirement map and the dossier draft under each job. Not measured: no dossier has been
generated by a real provider yet, so their quality is unknown until the first VPS run.

**Daily order on the VPS (`deploy/collect.sh`):** collect, then `triage --limit 200`, then
`dossier --limit 30`. The two AI steps cannot fail the run (no keys or spent quotas: they are skipped).

**Job families (M17; proposal of 19 Nov 2026, slices F.1 and F.2 built).** The desired-work score above describes
the AI deployment target only. The wider salaried market (strategy, operations, product, partner and
revenue operations, analytics, research, project delivery) scores low on it, so it is lost in three places
before anyone sees it: self-pruning (`low_rank`, a live job whose desired-work score is 0 outside the best
pre-ranked jobs), the publish reserves (`min_fit`), and the shortlist SKIP line. Families add a second,
independent reading of each job; they never replace the desired-work score.

Dimensions kept apart: primary family (title and duty evidence from `config/role_families.yaml`), AI
intensity (distinct AI phrases; never decides the family), level evidence (early-career, senior or
unstated: a title without "Senior" is unstated, not junior), work eligibility (unchanged, M14) and the final
recommendation (since 30 Dec 2026 the title's family decides what may reach APPLY NOW, see below). Rules: an `exclude` title (engineering management, test engineering,
ML research, software build, annotation and content, quota sales) is OUT with its reason; consultative
presales titles are F2 and never caught by the sales exclusion; an ambiguous title counts for a family only
with a duty of that family; the highest score wins only when strictly ahead and backed by a title phrase or
`duty_min` duty phrases; a tie among families with such evidence is REVIEW; thinner evidence is NONE.

An explicit AI deployment title from `priority_title_phrases` outweighs ordinary implementation keywords.
Title exclusions still apply first. Direct AI Career ranks F1 first within each application class.
Level reads, in order: the title (`senior_titles`, `early_career_titles`), the years asked, then the posting's
wording (`senior_phrases`, `early_career_phrases`), which decides only when one side has more hits. A senior level
moves APPLY NOW to REVIEW (soft: shown, with the reason); inside a class early-career roles sort first.
Measured 8 Dec 2026 against the years each posting states: senior precision 95% (recall 39% to 56%),
early-career precision 78% (recall 37% to 41%); in-sample, as no older site file was kept.
An early-career role whose title names `entry_level_apply_family` (F1) needs only the REVIEW line for APPLY NOW:
the 1,500-character cut can leave too little of the duties after a company introduction (3 jobs on 8 Dec 2026).

**What may reach APPLY NOW (30 Dec 2026, `role_families.yaml apply_gate`, `families.apply_kind`).** The desired-work
score counts words, and "training", "operations" and "integration" are in most postings: of the 557 APPLY NOW rows
read that day, electricians, technicians, account executives, SAP specialists and working-student jobs were on the
list, while deployment strategists at 0.33 were not. So the kind of role comes first and the score second:
- a clear title of a target family (F1, F2) at any level but senior needs `target_min` (0.30);
- a title of F3 to F9, or a less certain F1 or F2 title (`less_certain`, `also`), needs the usual line (0.35) and an
  early-career level or `ai_phrases_min` AI phrases in the posting;
- a title that names none of these, only a general word (`not_enough_alone`) or a specialist product
  (`specialist_titles`) stays REVIEW at most;
- SKIP: a family of OUT; NONE with a score under the line and no ambiguous title; a student job; a title or stated
  requirement for a language the owner does not have at the level asked. A language to check, or a posting written
  in one the owner speaks below professional level, moves APPLY NOW to REVIEW with the question.
Inside a level, a posting with `rules.CODING_HEAVY` (3) or more kinds of coding demand (`Job.coding_asked`, counted on
the whole posting by enrich) comes after the others and carries a question; it is never hidden.
Measured on the live file of 30 Dec 2026: APPLY NOW 642 to 371 published jobs, 79 of them new. In-sample: the rules were written from the same list.

Shadow run on the published file of 18 Nov 2026 (7,823 jobs; descriptions cut to 1,500 characters there):
F1 343, F2 1,289, F3 344, F4 163, F5 176, F6 178, F7 210, F8 13, F9 312, REVIEW 228, NONE 3,760, OUT 807.
682 jobs with a family are not shown by today's shortlist (531 of them SKIP; 144 with early-career
evidence). 2,119 jobs shown today have no family (OUT or NONE), so a family-only view would lose them: family
views are added beside the desired-work views, never placed in front of them. 4 APPLY NOW jobs are OUT
(engineering manager, full-stack, SDET, account executive). F8 is small because the published file is chosen
by desired-work score: research roles rarely reach it. The real recovery count needs `jobcopilot families` on
the VPS, where data/jobs_live.jsonl adds the S0-dropped records by family (title only). Accuracy: not measured;
`config/family_labels.csv` holds 98 real postings with a proposed family for the owner to review.

Later slices, each after the one before is measured:
- F.2 (built, 19 Nov 2026) Keep families from disappearing early. In the collect save step every live
  S0-pass job is classified once (`families: ...` line in the collect report, by family, NONE and OUT
  included). A job with a primary family (F1 to F9) or REVIEW is never self-pruned
  (`freshness.keep_families`, default true; the report counts the jobs this kept). The publish step adds a
  family reserve: the best `site.max_jobs_family` (300) of each of F3 to F9 and REVIEW by visa then S1 (F1 and F2:
  `site.max_jobs_target`, 1,500 each, by fit; both since 30 Dec 2026 with senior titles last),
  whatever their fit; NONE and OUT get none, and a CLOSED visa is never
  published. Eligibility, the shortlist classes and the views are unchanged. 300 is a starting value: the
  VPS numbers of F.1 were not available, so the first F.2 collect report is the measurement (jobs kept from
  pruning, which grows the working file; site size). Pruned jobs already stored as minimal records return
  in full when their board is next read (within the 7-day rotation). Speed: a phrase is looked up only when
  its first word is in the text, then confirmed by a substring search over the normalised words, instead of
  one regex per phrase; the classifier reads the first `description_chars` (1,500) of the posting, what the
  site shows and what F.1 was measured on. Same result as F.1 on all 7,823 published jobs of 18 Nov 2026.
  The first F.2 build read every word run of the full 2,000 characters and failed the scale test (save
  stage 739 s on CI for 350,000 S0-pass jobs, about 50 s before F.2); on the synthetic postings this
  version is 2.3 times faster. A per-run memo (8-byte hash of title, level, years and the text read)
  classifies a repeated posting once: 670 of the 7,823 published jobs repeat a text. The scale test passes
  (run 44516999717: stages after collect 300 s of 600, save 253 s), but its 500,000 jobs repeat 10,000
  texts, so the memo hides most of the cost there; on the VPS, where most texts are unique, about
  164,000 classifications a run are expected to cost a few minutes, to be read from the first F.2 report.
- F.3 Views: "Employment Now" (any family, early-career or unstated level, eligibility as today) and "Direct
  AI Career" (F1, plus F2 to F9 with AI intensity), both filters over the same deduplicated file; a family
  filter, the primary-family reason and the recommendation reason on each row. Labels, decisions,
  evaluations and application records are untouched.
  Built 20 Nov 2026 (`jobcopilot/shortlist/focus.py`, `/shortlist?focus=now|ai&family=F1..F9|REVIEW`):
  "any family" means F1 to F9 or REVIEW; every shortlist class is shown, a SKIP for fit included, and a
  job whose eligibility is closed never is. Each row shows its family, reason, level and AI phrase count.
  Families are classified once per published file when a family view first opens (about 1.5 s for
  10,000 jobs in a cloud session) and kept until the file changes.
- F.4 Resume emphasis: three evidence-safe narratives chosen by family (A AI solutions and implementation:
  F1, F2; B business consulting and operations: F3, F4, F6, F9; C research and analytics: F5, F7, F8).
  The four existing `config/resume.yaml` variants (forward_deployed,
  deployment_strategist and solutions_consultant under A, transformation under B) stay; C is the one new
  narrative. Selecting and ordering only verified statements, with the existing factual checks.
Thresholds (`title_weight`, `duty_cap`, `duty_min`, level years, reserve sizes) stay starting values until
the reviewed labels and the VPS shadow numbers support a change.

**Evaluation set:** 30 jobs labelled by the owner (apply / maybe / no + reason). Every rule
or prompt change must keep agreement with the labels, and no fitting job may be
blocked on a soft requirement.

## 7. Fit-and-Reach dossier (M7, M9)

1. **Gates**: visa verdict, language, licence.
2. **Point-by-point fit map**: each requirement -> PROVEN / TRANSFERABLE / BRIDGEABLE
   (with a 30/60/90-day plan) / HARD-MISSING -> evidence or bridge -> talking point.
3. **Value pitch**: three generated options in one template ("You are hiring because
   [problem]. In 90 days I would [deliverable], the way I [proof]."), plus a question
   version for outreach. Labelled hypotheses; the first conversation tests them.
4. **Reach plan**: hiring manager, 2-3 team members, recruiter; legitimate places to
   find them; angle per person; one proof-of-work idea; warm paths first (people from your school
   and past employers); new jobs first; follow-ups at day 5 and 12, then stop.

Built (slice V4.9): the referral and warm-path finder, `jobcopilot/reach/paths.py`, shown on the Network page
(`/network`), as step 5 of each application pack and as a badge on shortlist cards. Rules only: no AI call,
no network request. Sources: the owner's own connections export, pasted on the Network page and stored as
`contacts.csv` next to `events.jsonl` (name, company, position, profile link, connection date; e-mail
addresses are dropped), and the shared backgrounds in `config/network.yaml`. Output per employer: the
contacts whose company is that employer (legal forms and punctuation ignored; a name that only starts the
same is shown as "possibly related"), people-search links for the owner to open (employer with each shared
background, and its recruiters), and a draft of the ask built from the owner's evidence statement with a marked
line the owner writes. Fixed rules: no person is named who is not in the owner's own export; the system never
opens or reads a profile or a search result; the contacts file is never in git, never copied to GitHub by
sync-oracle and never sent to an AI provider; a recorded outreach is a `contacted` event with the kind of
path (direct, background, cold) and no name; nothing is sent. Follow-ups on day 5 and 12 are listed on the
Network page.

## 8. Application kit (M8)

Built (slice V4.6): the application pack, `jobcopilot/apply/pack.py`, shown at `/jobs/{id}/pack` and saved as
text at `/jobs/{id}/pack.txt`. Rules only, no AI call. It holds what to settle first, the capability-profile
points to lead the CV with (chosen and ordered, never reworded), a cover note draft, and the form's questions
(from `data/forms.jsonl`, else read from Greenhouse, Recruitee or Ashby when the page opens, kept one hour).
Sources: `config/capability_profile.md`, the `statement` of each `config/portfolio.yaml` item (every number in
a statement must appear in the profile: tested), `config/answers.yaml`, `config/eligibility.yaml`.
Fixed rules: no fact about the employer is written (the draft leaves a marked line for the owner); an
`unverified` item is never written about; a right-to-work question is answered only from a status confirmed
for that country, and the shortlist's cautious assumption is not one. "I applied" from the pack records the
evidence used in `events.jsonl`. Nothing is submitted.

Built (slice 6.2): long answers drafted from the dossier, `jobcopilot/apply/answers.py`, run by
`jobcopilot draft-answers` and written to `data/answer_drafts.jsonl`. Only for a job with an S3 dossier and
known form questions; only free-text questions that no owner file answers are sent (a right-to-work, visa or
sponsorship question, a question `config/answers.yaml` matches, a choice field or a file field is never sent).
What goes to the provider: the capability profile, the posting, the dossier and the question labels. A draft
that mentions work authorisation, a visa or sponsorship, or holds a number not in the capability profile, is
thrown away. The pack shows a kept draft only where nothing else answers the question, marked "draft, edit
before use", and adds a check to verify every claim. Nothing is submitted.

Built (slice T.3): per-job resume tailoring, `jobcopilot/apply/resume.py`, from `config/resume.yaml` (the owner's own
lines) with the layout preamble of `resume/master_resume.tex`. An explicit variant wins. Otherwise
`family_variants` in the resume config selects deployment, transformation or research and analytics.
The title refines the choice within the family, falling back to the first listed variant.
Unmapped families use title matching and the default. The variant controls headline, summary and
section order. Every bullet carries desired-work groups and the posting's matched groups rank them,
each entry keeps its `min`, the page holds at most `max_bullets`, and when pdflatex is installed the page is
measured. If it overflows, try compact spacing at the same font size before dropping the lowest-ranked
bullets until it is one page. If minimum content still overflows, use the template's small body
text size and check the page count again. Lines are chosen and ordered, never
reworded, and every number in `config/resume.yaml` must appear in the capability profile or the master resume
(tested). Shown on the pack page with `/jobs/{id}/resume.tex` and, where LaTeX is installed, `/jobs/{id}/resume.pdf`;
The server image includes pdfLaTeX. Shortlist PDF downloads reuse the job assessment without reading
the employer form. Two builds at most run concurrently per process. Only verified one-page PDFs are served.
`jobcopilot resume --job ID` writes `applications/<id>/Resume.tex` and `Resume.pdf`. Nothing is submitted.

Still later stage:

Form questions pre-read for more ATSs, optional Playwright fill that stops before Submit.
Records which CV and answers went where.

## 9. Logger (M10)

Authenticated /workday combines the 278 boards in config/workday_manual.txt with the live registry.
The latest failures and deferrals come from run_health.json. Public links use validated board tokens.
The authenticated /guide and /guide.txt share one source for the daily workflow and AI handoff.

The portal and daily Telegram digest show progress toward `applications.daily_target` in India time.
Only the first recorded application for each job counts. The seven-day total includes today.
The daily goal links to Direct AI Career across all markets.

`events.jsonl`, append-only (a `shown` event with no job_id marks a Today visit; Today shows jobs first seen after the last one): seen, judged, shown, skipped(reason), saved, applied,
form_question, contacted, replied, interview, rejected(stage, reason), offer, gap_found. A decision's
payload carries the job's `title` and `company` (and for a skip `reason` and reason `tags`, the same chips
as label mode), so the learned ranking can use it after the job closes. A job labelled "no" leaves the
new-jobs view of Today and stays under "all".
Views: **Pipeline**, **Gaps** (recurring missing requirements across best matches = the
learning list), **What works** (rates by country, channel, angle; repeated skip reasons
proposed as rules, adopted only on approval), **Market Fit Map** (weekly: which role
families have the most strong, visa-OPEN fits, and how demand moves).

## 10. Repository layout

```
ARCHITECTURE.md  CLAUDE.md  AGENTS.md  README.md  task.md  AUDIT_LOG.md  LEARNINGS.md
pyproject.toml   docs/CLOUD_RUNBOOK.md  docs/ORACLE_DEPLOY.md
Dockerfile  compose.yaml  deploy/collect.sh  deploy/oracle/ (install, update, backup, systemd units, nginx site) (5.1)
.github/workflows/deploy-oracle.yml (manual SSH deploy, 5.1)
config/      preferences.yaml  visa_rules.yaml  capability_profile.md  eval_labels.csv
             seed_boards.csv (1.3)  answers.yaml (phase 6)
jobcopilot/  models.py  config.py  cli.py
             registry/ collect/ enrich/ visa/ match/ logger/ ai/ dossier/ site/   (added by slices)
data/        companies.csv  site_jobs.jsonl  run_health.json   (on the `data` branch; jobs_live.jsonl in the Actions cache)
             sidecars written by the AI steps, on the VPS only: s2.jsonl  forms.jsonl  dossiers.jsonl  answer_drafts.jsonl  ai_cache.jsonl
             On the VPS (5.1): /srv/jobcopilot/{data,cache,state,backups}; state/ holds events.jsonl and eval_labels.csv
             GitHub pulls from the VPS (.github/workflows/sync-oracle.yml): state/ to the `state` branch,
             data/ to the `data` branch when newer; the GitHub collect is the fallback after 30 h without a run
tests/       test_contracts.py, one test file per module, fixtures/
resume/      master_resume.tex  master_cover_letter.tex  fonts  logo
.github/workflows/ci.yml   collect.yml (4.1)
```

## 11. Build phases

| Phase | Content | Needs from the owner |
|---|---|---|
| **1. Feed** | M1 registry, M2 collectors, M3 enrichment, M4 visa layers 1-3, M5 S0-S1, `data/` files, run health, tests | Nothing to start. Later: API keys for Reed, Adzuna, NAV, France Travail |
| **2. Website** | M11 job system with Today page, Apply/Save/Skip, M10 logger and views; runs locally first | Nothing to start |
| **3. AI** | M6 router, S2 and S3, M7 dossier, M4 layer 4 (form pre-read) | Free API keys; 30 evaluation labels; starter capability profile |
| **4. Automation** | GitHub Actions schedule, private repo, security pass | A private GitHub repo |
| **5. Oracle** | One image on the VPS shared with the trading agent: website (loopback :8000, login; public through the host's Nginx and Cloudflare once a hostname exists) and the daily collector (systemd timer, low CPU share), daily backup of decisions and labels; manual deploy workflow over SSH | The 3 SSH secrets the trading agent already uses; a hostname later |
| **6. Applications** | M8 application kit, M9 follow-ups, Telegram | Decisions on subscription and Telegram |

## 12. Contracts and stack

**Contracts** live in `jobcopilot/models.py` and are the only shapes modules exchange:
`Company` (one row of `data/companies.csv`), `Job` (one line of `data/jobs_live.jsonl`,
id = first 16 hex of sha1 of `ats:board:external_id`, stable forever; `Job.ats` is an `Ats` value: the 13 ATSs
of section 4 or `feed`), `Event` (one line of
`events.jsonl`), `RunHealth` (`data/run_health.json`; `skipped` lists keyed feeds not read because
their key is missing, as "feed: missing NAME", which is not a failure; `breakers` maps each host whose
circuit opened to the failure count and last error). `Job` salary fields: `salary_min/max/currency/period/eur_year` hold the guaranteed base figure;
`salary_variable_eur_year` and `salary_variable_raw` hold a not-guaranteed one. `salary_source` says where the base figure came from: "posting" (the source's own salary fields, kept) or "text" (parsed from the description, re-derived on every run so a corrected rule reaches jobs kept from earlier runs). Adding a field: update models.py,
this section and a test in the same PR. `Job.from_dict` ignores unknown fields so old and
new files stay readable.

**Storage:** flat files. `jobs_live.jsonl` is the working file: sorted by id, descriptions cut to
2,000 characters (`STORED_DESCRIPTION_LIMIT`; a fetch keeps up to 6,000, `DESCRIPTION_LIMIT`, and is
enriched on that full text first). The enrichment cache (`.cache/enrich.json`, one line per entry) is
keyed by title, location and the first 2,000 characters, so a stored job finds the entry its full text
made and is never enriched again on the cut text; the entry also holds the visa engine's posting phrases
found in the full text. A cache miss (changed rules, rates or phrases) re-enriches a kept job on its
stored 2,000 characters. The file never goes to git (GitHub rejects files over 100 MB) and lives gzipped
in the Actions cache. It is never held in memory (slice 4.5: 570,000 jobs ran the 7 GB runner out of
memory): the runner judges each board's jobs as they arrive and spills them, then merges yesterday's
file and the spill line by line in id order; the pipeline streams the file three times (enrich, S0 and
visa into a work file; the texts of the embedding candidates; the final write with S1 scores, repost
counts, the site set and each board's best score) and keeps only per-job summaries in between. The run
report prints the process's peak memory. An S0-dropped job keeps a minimal record only (`runner.MINIMAL_FIELDS`: id, ats, board, external_id,
company, title, url, location_raw, first_seen, last_seen, status, s0_reason), enough for absent = closed,
the unverified-job expiry and repost detection (an old job purged by `max_job_age_days` is such a drop); it keeps its verdict until its board is read again, so a
preferences change reaches it within one rotation. The published file is
`site_jobs.jsonl`: live, S0 pass, visa not CLOSED, the best `site.max_jobs` (3,000) by visa then
S1, descriptions cut to 1,500 characters (best first; under 20 MB for 100,000 input jobs, tested).
Next to it the fit list (the best `site.max_jobs_fit`, 3,000, by `fit_score` in any market) and the Europe
reserve (the best `site.max_jobs_europe`, 3,000, in the Europe view) and the India reserve (`site.max_jobs_india`, 2,000)
and the family reserves (section 6). In all of these but the global list a senior or executive title comes last. A market
kept apart (`apply_queue.separate_markets`, the US) competes in none of them: it has `site.max_jobs_separate` (500)
places of its own, for jobs with some desired work or an open visa route, open routes first. On 30 Dec 2026 US jobs held
3,223 of 9,887 places, and 1,790 more went to senior titles elsewhere, while 1,000 of 4,700 India jobs were published.
Shrink guard: a run whose file would hold under half of the published one (with at least 200 published) is
held back once: it is written to `site_jobs.jsonl.rejected`, the site keeps the previous jobs and the collect
report says so; a second run in a row that is as small is published, so a real drop waits one run only
(`publish.SHRINK_*`, starting values).
`fit_score` (M16) is a Job field: 0 to 1, set for every live S0-pass job, 0 for an S0 drop. A board with 5 consecutive failed reads backs off to one
retry in 28 days until a read succeeds (`runner.FAILURE_BACKOFF_*`). A years figure above 15 is read as the
employer describing itself, not a requirement. Country names and cities outside the markets are mapped
(`enrich/location.py`) so S0 can drop them: an unknown country still never drops a job.
The website reads it when present, else `jobs_live.jsonl`. The scheduled run force-pushes one orphan
commit to the `data` branch, so neither `data` nor `main` grows history.

**Stack:** Python 3.12, `httpx` and `pyyaml` at the core. Optional groups added by the slice
that needs them: `enrich` (langdetect), `match` (fastembed), `site` (FastAPI, uvicorn, Jinja),
`dev` (pytest, respx, langdetect so enrichment tests run in CI). Tests that touch real APIs carry `@pytest.mark.live` and never run in CI.

**Config gotcha (found 12 Oct 2026):** YAML reads bare `NO`, `ON`, `OFF`, `YES` as booleans.
Country code `NO` must be quoted, and no config key may be named `off`. A test guards this.

**Repo privacy:** the GitHub repo starts from a clean orphan commit. V3 history (career
documents, profile files) stays local under tag `v3-final` and is never pushed.
