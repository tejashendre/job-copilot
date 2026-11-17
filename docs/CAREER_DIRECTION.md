# Career direction and evidence (decided 17 Nov 2026)

Record of a cloud session with Tejas on 17 Nov 2026. It explains why `config/target_profile.yaml`
and `config/portfolio.yaml` read the way they do, and what the next local session should do.
Facts marked "owner statement" come from Tejas in that session and are not yet in
`config/capability_profile.md`.

## 1. The decision: target work

Final, in Tejas's words (condensed): early-career, business-facing roles that identify operational or
commercial problems, evaluate where AI creates value, design practical solutions, and build or
coordinate AI-enabled workflows. Direct work in stakeholder discovery, business analysis, solution
design, AI-assisted prototyping, testing, demos, implementation and adoption. Any employer type: AI
product companies, enterprise software, startups, consultancies, internal transformation teams.
Levels: Analyst, Associate, Junior Consultant. "AI" is not required in the title. Judge each job on
responsibilities, verified fit, mandatory qualifications and work eligibility.

Deprioritised: pure software engineering, model research, repetitive AI annotation, generic content
production, cold outbound sales, roles without real problem-solving or implementation work.

Encoded in `config/target_profile.yaml` (status approved, 17 Nov 2026). Target levels are recorded
there but not read by code yet.

## 2. Forward deployed engineer: how close Tejas is

The role is one loop: find the problem, design the solution, build it, test it, roll it out.

| Stage | Evidence | Strength |
|---|---|---|
| Find the problem | Zalando partner consulting, advisory practice, PitchBook | Strong |
| Design the solution | ESCP MSc, advisory practice, academic consulting cases | Strong |
| Build | About ten working personal systems across Python (CUDA, faster-whisper), JavaScript (Chrome MV3), Next.js, Streamlit, n8n, an MCP server; all built with AI coding assistance | Strong breadth at prototype level; unaided coding unproven |
| Test | Dictate Local 20 regression suites; Job Copilot test suite; PitchBook QA 99 to 100% | Proven |
| Roll out and adopt | Advisory clients run the execution system alone | Proven with people, not with a deployed AI system |

Verdict (17 Nov 2026):
- Credible now for the hybrid roles: AI implementation or deployment analyst/associate, deployment
  strategist, solutions consultant, AI transformation associate.
- Realistic reach for forward deployed roles at startups that hire on shipped work.
- Stretch for engineer-titled forward deployed roles that run live coding rounds.

The two unfinished projects (Agentic Voice CRM, Supply Chain Reconciliation) are the most
forward-deployed-shaped work in the portfolio: enterprise integration (Salesforce) and an operations
and finance workflow. Finishing one, ideally used by one real person with a measured result, closes
the main evidence gap faster than any new project.

Remaining gaps: coding without AI help (interview rounds test it); one deployment for a real user.

## 3. Project facts (owner statement, 17 Nov 2026)

| Project | Status per owner | Notes |
|---|---|---|
| Dictate Local | Working | Public repo |
| FocusLock | Working | Public repo |
| AI paper-trading simulator | Working | Simulated orders only |
| Job Copilot | Working | This repo |
| SpendSignal AI | Working | Public repo |
| Telegram Gemini Bot | Working | The n8n Telegram financial-analyst automation, renamed. Same project as the "Serverless AI Financial Analyst" card on the V1 site |
| AI Video Pipeline | Working, Tejas's own | Includes a local MCP server |
| n8n workflows (competitor, markets, content, application tracker) and the self-hosted n8n platform | Working | Demo videos on the V2 site branch |
| Shopify OS 2.0 theme | Working | Implementation work sample |
| Agentic Voice CRM | Not working, not completed | Needs to be activated and finished |
| Supply Chain Reconciliation | Not working, not completed | Needs to be activated and finished |
| Careers with TJ | Tejas's YouTube channel | |

Open questions for Tejas (not settled in the session):
- Private Capital Pipeline: the V2 site calls it "Work in progress"; the owner statement says
  everything except the two above works. Which is true?
- Medical Startup Explainer Videos: is this client work for a medical startup? If so, it is the only
  item delivered for an outside party and belongs in the evidence file.

To let the system write about these projects, add their facts to `config/capability_profile.md`
(Tejas edits it; it is the only file sent to AI providers), then move the items in
`config/portfolio.yaml` from `unverified` to `independent_system` with a statement.

## 4. Public profile findings (web search, 17 Nov 2026)

- A search for the name alone finds nothing about Tejas; with ESCP, Zalando and PitchBook it finds:
  - two LinkedIn profiles under his name (linkedin.com/in/tejashendre and
    linkedin.com/in/tejas-hendre-282380182): merge or close one;
  - an old site at tejashendre.vercel.app that, per the search summary, still says "MSc candidate"
    and "270 to 280 companies monthly" (current figure 300+): update or take down.
- Careers with TJ is not linked to Tejas anywhere public yet.
- The V2 site (portfolio repo, branch `v2-2027`, not deployed) has the sharper positioning line:
  "I turn messy business processes into workflows teams can use, with AI where it helps."
- The V1 site's Job Copilot card ("62/62 acceptance tests", SerpApi, LaTeX) describes an older version.

## 5. Job coverage and the next sources

Read today: 14 ATS adapters (Workday, Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Recruitee,
Personio, Teamtailor, BambooHR, Breezy, Pinpoint, Rippling) and 13 feeds. Workday was merged on
3 Nov 2026 (slice W.1).

Not read yet, in the order of `docs/STATUS.md`:
1. schema.org JobPosting reader: one reader for every career site that publishes Google for Jobs
   data, whatever system is behind it (custom sites, Oracle, iCIMS and others).
2. SAP SuccessFactors (documented XML feed).
3. Softgarden was skipped: HTML widgets only.

Common Crawl and Workable refuse cloud sessions, so employer counts per system can only be measured
from the home network.

## 6. Next local session (Tejas's machine)

1. Pull this branch (`claude/happy-shannon-002gwl`) or its merged result.
2. Run slice L.1: Common Crawl discovery and the 6,152 unverified Workable tokens from the home
   network; record employer counts for SuccessFactors and for sites publishing JobPosting data.
3. Push the local results to GitHub so cloud sessions can use them. Never push anything from
   `99_PRIVATE/` or `TJ_PRIVATE_VAULT/`.
4. Update `config/capability_profile.md` from the Career OS with the working projects in section 3.
5. Then open the slices for the JobPosting reader and SuccessFactors, one per session.
6. Separately: finish and activate the Agentic Voice CRM.
