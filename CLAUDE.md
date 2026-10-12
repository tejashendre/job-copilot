# CLAUDE.md - Job Copilot V4

This file is what a cloud session knows about the owner's rules. Tejas's machine-wide
rules do not exist in the cloud, so the ones that matter are restated here.

@AGENTS.md

## Read order, every session
1. `task.md`: find the first unchecked slice. Work on that slice only.
2. The last entry of `AUDIT_LOG.md`.
3. The `ARCHITECTURE.md` sections the slice names. Do not read the whole file unless the slice says so.
4. `jobcopilot/models.py`: the data contracts. Do not change a field without updating ARCHITECTURE.md section 12 in the same PR.

## Environment
The SessionStart hook runs `scripts/install_pkgs.sh` (editable install with dev extras). If an import
fails anyway, run `pip install -e ".[dev]"` from the repo root, then continue.

## Slice protocol
1. Branch `slice/<id>-<short-name>` from `main`.
2. Build only what the slice lists. No refactors outside it, no extra features.
3. `pytest -q` must pass. Tests that call real job-board APIs are marked `@pytest.mark.live` and are run by hand, never in CI. Every network adapter also gets an offline test against a saved fixture in `tests/fixtures/`.
4. Tick the slice in `task.md`, append a 3-line entry to `AUDIT_LOG.md` (what was built, evidence such as test counts or measured numbers, next slice).
5. Open a pull request titled `Slice <id>: <name>`, with the measured results in the body. Then stop.
6. If the slice is ambiguous or blocked, do not guess: write the question in the PR body under "Blocked", commit what is done, and stop.

## Owner's rules (non-negotiable)
- Never use the em dash character (U+2014) anywhere: code, comments, docs, commits, PRs. Use a hyphen or a colon.
- Never invent a metric, date, salary threshold, visa rule or employer fact. Unknown stays empty, with a note.
- Never commit secrets. Keys come from environment variables only; `.env` is never tracked.
- Soft requirements (years of experience, degree, preferred qualifications, tools) never block a job.
- Never generate an answer that misstates work-authorisation status.
- The system drafts; it never submits an application or sends a message.
- Only `config/capability_profile.md` may be sent to an AI provider. No other personal data.
- No login bypass, no CAPTCHA solving, no scraping behind a sign-in. Identify with a clear User-Agent, respect rate limits.
- Prefer the standard library. Add a dependency only when the slice needs it, in `pyproject.toml`.

## Budget discipline (sessions run on paid credit)
- Read narrowly: grep to the section you need. Never read `data/` files whole.
- Keep each session to one slice. Finish, open the PR, stop.
- Mechanical work (adapters, fixtures, tests) does not need deep reasoning; keep it short.
