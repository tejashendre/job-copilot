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
fails anyway, run `python3 -m pip install -e ".[dev]"` from the repo root, then continue.
Always run tests as `python3 -m pytest -q`: the bare `pytest` on PATH is a separate tool install
without this package.
`langdetect` may fail to build against the system setuptools; if so, install it inside a venv
(`python3 -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]"`) and run tests there.
Workable (apply.workable.com) blocks cloud IPs with HTTP 429; its live test runs on Tejas's machine.

## Slice protocol
1. Work on the branch the session gives you (for example `claude/...`), created from `main`.
   Never push to `main` directly: it is unprotected on the free GitHub plan, so this rule is the protection.
2. Build only what the slice lists. No refactors outside it, no extra features.
3. `pytest -q` must pass. Tests that call real job-board APIs are marked `@pytest.mark.live` and are run by hand, never in CI. Every network adapter also gets an offline test against a saved fixture in `tests/fixtures/`.
4. Do NOT edit `task.md` or `AUDIT_LOG.md`: slices run in parallel and those files would conflict.
   Put a 3-line log entry (built / evidence with numbers / follow-ups) at the top of the PR body;
   the reviewer copies it into `AUDIT_LOG.md` and ticks `task.md` when merging.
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
