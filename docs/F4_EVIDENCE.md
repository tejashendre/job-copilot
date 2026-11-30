# F.4 evidence and review record

Owner authorization is the 30 November 2026 F.4 instruction in this chat. Changes to owner-authored
sources are presented together in this PR for review. The generator selects and orders exact source
sentences. It has no AI rewriting step.

## Selection

The existing classifier reads title and duties. F1/F2 select A, F3/F4/F6/F9 select B, and F5/F7/F8 select C.
Within A, existing title phrases choose forward_deployed, deployment_strategist or solutions_consultant,
with deployment_strategist as default. B chooses transformation. C chooses research_analytics.
REVIEW, NONE and OUT retain the existing title/default fallback. Explicit CLI overrides take precedence.
The pack and CLI explain the family result or fallback. Narrative C leads with employment, skills and education, omitting the personal-systems section.
It adds fixed source-level emphasis
for PitchBook company validation and metric reconciliation and Zalando analytical evidence. These
weights affect resume bullet ordering only.

## Approved facts and their scope

| Evidence | Source and definition |
| --- | --- |
| PitchBook, March 2023 to August 2024 | Owner approved 3,000+ companies, 8-14 metrics/company, 270+ to 300+ monthly coverage, personal processing approximately 25-30 to 5-8 minutes with Perplexity and human verification. |
| $800M+ | Transaction value connected with institutional investment and commercial due diligence supported by research. No investment ownership. |
| 99-100% | Owner-reported individual research quality. Measurement basis unconfirmed. Removed SLA/defined QA interpretations. |
| Zalando, January to April 2026 | Owner approved 40+ Salesforce cases, 30 prospective brands, eight manager-approved onboarding decisions, MicroStrategy analysis and cross-functional coordination. |
| 15 aggregate team hours weekly | Estimated Gemini workflow opportunity. No achieved savings. |
| Independent client work | Owner approved 12+ professionals, reusable LaTeX frameworks and client-operated workflows; project-based and concurrent. Interior design workflow processed 114 assets into 45 reels and 11 carousels. |
| Outlier, October 2024 to February 2025 | Contract LLM rubric evaluation. |
| 185,032 listings / 2,911 boards | AUDIT_LOG, 14 October 2026, run 38533375993. Live working listings and boards successfully read, distinct from published shortlist. |
| 10,191 published roles | AUDIT_LOG, 20 November 2026 VPS run. Separate snapshot from October listing count. |
| 1,064 tests passed | AUDIT_LOG, 20 November, after PRs 69-73, with 4 skipped and 23 deselected. Historical count. |
| 600,000 jobs, 0.36 GB, 3 GB budget | AUDIT_LOG, 27 October, slice 4.5 synthetic stored-job memory test. Separate from live run memory. |
| Independent n8n platform | Owner approved Oracle Cloud/PostgreSQL, Cloudflare Tunnel/Access, seven MCP workflows, backups, restore drill and migration with rollback. |
| Agent governance | Owner approved Claude Code/Codex rules across 12+ projects and extensive AI implementation assistance. |
| Trend Samjho | Owner approved scheduled collection, multilingual agent-assisted production, coded checks, human approval and manual publishing. |
| Wedding and healthcare automation | Prototypes. |
| ESCP / Mumbai grades | Existing master resume, GPA 3.70/4.00 and CGPA 8.33/10. Retain French Grade de Master / DEAMIE. |
| Imperial | Existing master resume, Business Strategy & Consulting summer school, 2021, 50% scholarship. |
| Credentials and leadership | Existing master resume, CS50, McKinsey, Google PM, Lean Six Sigma, INSIDE LVMH, HPAIR, Rotaract and ESCP ambassador. CAPM is scheduled December 2026 per owner. |
| Academic consulting | Existing master resume, projected team case EUR 1.6B across 45M customers. |
| Languages | Owner confirms Hindi and Marathi native. Existing preferences already accept both at native level. |

## Blocked pending owner confirmation

- Earlier internship titles have no corrected replacements or individual dates in the supplied evidence.
  Retain Nestle Corporate Affairs & Sustainability Intern and Infra.Market Category Management Intern,
  with the existing combined 2022 to 2023 date. Confirm exact titles and dates before changing them.
- Individual quality measurement basis remains unconfirmed. No defined QA pass-rate claim.

## Current owner-supplied master (30 November 2026)

The supplied Tejas_Hendre_Master_Resume.tex supersedes the earlier master body and layout.
Its layout preamble now drives generated resumes. One editorial adjustment retains the earlier owner's
explicit quality-measurement caveat in place of the new file's unexplained "individual QA" wording.
The original uploaded file remains intact.

It resolves consulting through Present, India / Remote, German A1-A2, PitchBook's Data Analyst /
Morningstar Development Program Associate title and Outlier's AI Output Evaluator and Trainer title.
Resume configuration and the profile now agree with those statements. The internships retain their
combined 2022-23 date; individual dates remain unconfirmed. Native Hindi and Marathi remain recorded.
The eligibility preference file retains its existing German value because eligibility changes require
a separate measured slice. New project figures remain owner-reported and projected/modelled where stated.

## Verification

Representative outputs are generated separately under /workspace/f4-previews. Test and PDF inspection
results are recorded in the PR body. R.3 is the recommended next engineering slice.

All five requested previews compiled to one A4 page with pdflatex. pdftotext verified searchable
name, education, grades, scholarship, CAPM scheduling and native Hindi/Marathi in every PDF.
The existing template is dense with narrow margins, especially narrative B. These title-only
previews demonstrate deterministic selection without invented vacancy descriptions. Actual postings
can change bullet ordering. LaTeX packages were installed into the environment's user tree.
