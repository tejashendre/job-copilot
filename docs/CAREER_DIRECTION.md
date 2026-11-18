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
| Private Capital Pipeline | Working, live (owner, 18 Nov 2026) | n8n workflow; V2 site label out of date |
| Medical Startup Explainer Videos | Pilot designed for a medical startup (owner, 18 Nov 2026) | Outcome not stated |
| Careers with TJ | Tejas's YouTube channel | |

Settled on 18 Nov 2026 (owner statement):
- Private Capital Pipeline: live and working. The V2 site's "Work in progress" label is out of date.
- Medical Startup Explainer Videos: a pilot Tejas designed for a medical startup. It is the only item
  designed for an outside party. Whether the pilot ran, and any result, is not stated yet: unknown stays empty.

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

## 7. What job descriptions ask for (18 Nov 2026)

Sample: 31 distinct non-senior-titled roles posted since 1 Aug 2026 at 39 AI employers' own boards
(deployment strategist, forward deployed engineer and strategist, applied AI, solutions and value
consultant) in Europe and India. AI-native employers only: consultancies and Indian companies were not
in the sample. Counts are keyword counts, read by hand for the key roles.

Bottlenecks, largest first:
1. Hands-on technical proof, tested live. Python in about 25 of 31, LLM work (agents, RAG, evaluation)
   in about 30. Mistral's Associate AI Deployment Strategist asks for hands-on proof-of-concept
   prototyping (Python, JavaScript) and runs a 60-minute technical deep dive on LLMs.
2. Seniority. About 4 of 31 are open at Tejas's level. Mistral's associate role asks for 1 to 2 years in
   a client-facing strategic role (fits). OpenAI FDE asks for 5+ years and production-grade code;
   Cursor Forward Deployed Strategist asks for 6+ years.
3. Degree screen. Mistral and Celonis ask for a scientific or STEM degree; Tejas's degrees are business
   and digital project management. A referral or a portfolio link on page one is the way around it.
4. Language. Celonis DACH roles (including the Associate Applied AI Value Engineer) and OpenAI Codex
   Munich require German at business or native level; Tejas is A2. Paris and London roles at AI
   employers mostly run in English.
5. Location. Associate roles cluster in Paris and London. India roles at AI labs in the sample are
   senior (Anthropic Applied AI Architect, Bangalore: about 10 years); junior India roles are mostly at
   consultancies and Indian companies.

Implication: the business profile is not the bottleneck. Showing and defending technical work live is.
Two actions: finish the Agentic Voice CRM and be able to explain every design decision without notes;
practise for LLM deep dives (RAG, agents, evaluation, cost and latency) and small Python tasks without AI help.

