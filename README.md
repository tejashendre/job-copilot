# Job Copilot

A job search system that reads employers' own job boards every day, throws out what cannot work, and explains why each remaining job is worth applying to. It drafts. A person sends.

![Shortlist view](docs/media/shortlist.jpg)

## The problem

Job sites show old, copied and sponsored listings, and hide the two facts that decide whether an application is worth an hour: does the work fit, and can this employer hire you in that country? Checking that by hand does not scale past a few jobs a day.

## One day's run

Figures from the collection published on 30 December 2026.

| Stage | Result |
|---|---:|
| Employer boards read | 4,328 read, 171 failed and logged |
| Live listings held | 620,454 |
| Left after rules on role, language, licence and age | 153,795 |
| Scored by local embeddings | 15,000 |
| Published to the site | 9,887 |
| Listings closed because the employer removed them | 10,278 |

The registry holds 21,742 employer boards. Busy boards are read daily and the rest in a weekly rotation.

## How it works

```mermaid
flowchart LR
  A[Employer job boards<br/>13 systems] --> C[Collect]
  B[Public job feeds] --> C
  C --> E[Clean and enrich<br/>no AI]
  E --> R[Rules: role, language,<br/>licence, visa]
  R --> S[Local embeddings<br/>rank by fit]
  S --> L[LLM router<br/>triage and fit notes]
  L --> W[Private site<br/>apply, save, skip]
  W -->|decisions| S
```

It runs in Docker on an Oracle Cloud server, with a watchdog that restarts the site after two failed health checks and starts a collection when none has finished for 30 hours.

## Decisions worth explaining

| Decision | Why | Cost |
|---|---|---|
| The employer's own board is the truth | Copies elsewhere go stale | 13 board formats to support |
| A job closes only after a **successful** read no longer lists it | A failed request must not look like a closed job | Some closed jobs stay for up to 8 days |
| Rules first, embeddings second, LLM last | Most listings can be rejected for free | Rules need upkeep |
| Several LLM providers with failover | Free quotas run out and providers fail | Outputs must be checked against one schema |
| No automatic applying or messaging | A wrong answer about work rights is serious | A person spends time on each application |

## What broke, and what changed

- **One slow employer blocked 471 others.** All Workday boards shared one circuit breaker, so a few "too many requests" replies from some employers skipped the rest. The breaker is now kept per employer, with paced requests.
- **Lafayette, Indiana became India.** A bare "IN" was read as a country code, which put 22 of 243 published Workday jobs in the wrong country. Locations now go through one shared parser.
- **Good jobs were blocked by "6+ years".** 5 of 10 fitting jobs in the labelled set were rejected on soft requirements. Only legal, language and licence limits can block now.

## Try it

All personal settings in `config/` are sample data for a made-up person, Sam Example. Replace these with your own:

| File | What it holds |
|---|---|
| `config/capability_profile.md` | What you can prove, used for ranking |
| `config/target_profile.yaml` | The work you want |
| `config/eligibility.yaml` | Where you can work without a visa |
| `config/resume.yaml`, `config/portfolio.yaml` | Lines the drafts may use, never reworded |
| `config/answers.yaml`, `config/network.yaml` | Form answers and shared backgrounds |

Do this in a private copy: these files describe a real person once you fill them in.

## Tests

1,109 tests passed and 2 were skipped on 30 December 2026, all offline. A separate test runs the pipeline on 500,000 made-up jobs, and each stage after collection has to finish within 10 minutes.

```bash
pip install -e ".[dev,site,match]"
python -m pytest -q
```

## Limits

- It has one user, me. It has not been tested as a product.
- Fit scores are estimates from the posting text, not predictions of who gets hired.
- 171 of the 4,499 boards tried in this run failed, and 117 of those were Workday boards.
- This is a clean copy of the private system I run every day. My settings, decisions and job list are not in it, and its history starts here.

## How it was built

I set the requirements, the rules on what the system may claim, the evaluation and the acceptance checks. AI coding agents (Claude Code and Codex) wrote most of the code under tests and review. [ARCHITECTURE.md](ARCHITECTURE.md) has the full design.

Tejas Hendre · [tejashendre.com](https://www.tejashendre.com) · [LinkedIn](https://www.linkedin.com/in/tejashendre)
