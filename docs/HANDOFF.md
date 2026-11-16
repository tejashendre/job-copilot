# Handoff brief (16 Nov 2026)

For the next session. Read this instead of re-deriving the project state.
Source: `task.md`, `AUDIT_LOG.md`, `ARCHITECTURE.md`, `git log` on main at 3bf6c05, and a full
test run in a cloud session: 900 passed, 23 deselected (live and scale).

## 1. The tracker is behind the code

`task.md` and `AUDIT_LOG.md` stop at PR #42. These merged PRs are not logged there.
The reviewer should copy them into `AUDIT_LOG.md` and tick `task.md` (sessions must not edit those files).

| PR | Slice | What it added |
|---|---|---|
| #43 | Site | Login page with session cookie |
| #44 | 5.2 | Oracle to GitHub sync (labels, decisions, data, health report) |
| #45 | 4.6, 3.3 | Ranking learned from labels, purge of old jobs, S3 dossier, form knockouts |
| #46 | V4.1 | Europe shortlist on the website |
| #47 | V4.2 | Shortlist coverage, data quality, evaluation, alerts, repository guards |
| #48 | V4.3 | Every market scored once, employer watchlist, learned ordering, market page |
| #49 | V4.4 | VPS watchdog, safer sync, fewer Actions minutes, shortlist search and paging |
| #50 | V4.5 | Status finds the site's Nginx file; deploy accepts an HTTPS redirect |
| #51 | V4.6 | Application pack (CV points, cover note draft, form questions) |
| #52 | V4.7 to V4.9 | Collect disk fix, self-pruning, faster site, All jobs page, warm-path finder |

To tick in `task.md`: 3.3 (merged in #45) and L.1 (Common Crawl resilience, merged in #39; the
Workable re-run from the home network is not confirmed in the log, so check before ticking that half).

## 2. What is still open

Measured facts only. Nothing here was checked on the live VPS from the cloud session.

1. **S2 agreement number.** `config/eval_labels.csv` has 15 data rows; the harness needs 30.
   Action for Tejas, not for a session: label more jobs in label mode, then run `jobcopilot eval-triage` on the VPS.
2. **Application kit, later stage** (ARCHITECTURE section 8, "Still later stage"). Not built:
   - long form answers drafted from the dossier;
   - truthful CV changes as changed LaTeX blocks on `resume/master_resume.tex`;
   - optional Playwright fill that stops before Submit;
   - a record of which CV and answers went where (the pack already records the evidence used on "I applied").
3. **Form reads for other ATSs.** Forms are read from Greenhouse and Recruitee only (section 8).
   Which other ATSs expose form questions publicly is not verified: check each one live before writing an adapter.

## 3. Proposed slices (for Tejas to approve and copy into `task.md`)

These are proposals, not approved slices. Each is one session.

- **6.2 Long answers from the dossier** (O; ARCH 7, 8)
  For a job with a dossier and form questions, draft each free-text answer from the dossier and
  `config/answers.yaml`, shown in the application pack. Same fixed rules as the pack: no employer fact
  written, a right-to-work question answered only from a status confirmed for that country, any draft that
  mentions work authorisation outside that rule is thrown away. Done when: tests prove those rules and
  the pack shows drafts for a fixture job; all AI calls mocked.
- **6.3 CV block changes** (O; ARCH 8)
  Propose changes to `resume/master_resume.tex` as changed LaTeX blocks, chosen from capability-profile
  points only (reordered, never reworded beyond what the profile states). Output is a diff for Tejas to
  accept; the master file is never rewritten by the system. Done when: a test proves every number in a
  proposed block appears in the profile.
- **6.4 Form reads for more ATSs** (S; ARCH 8)
  First step is a live check, per ATS, of whether form questions are public. Build adapters only for the
  ones verified, each with a saved fixture and an offline test; list the others as "not public" in the PR.
- **6.5 Playwright fill that stops before Submit** (O; ARCH 8). Decision pending from Tejas: whether
  to build this at all. Do not start without that decision.

Suggested order: 6.4 (cheap, unblocks 6.2), then 6.2, then 6.3. 6.5 last or never.
