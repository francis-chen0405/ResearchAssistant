# ResearchAssistant V3 · 12 implementation prompts

Run one numbered file per chat in the ResearchAssistant checkout. Each file contains a complete phase. Lettered parts such as **06A**, **06B** and **06C** are steps inside that same assignment. Finish all parts and give one response. Keep the same working tree between chats.

## Start here

Paste this instruction into Codex. For later phases, change the two-digit number.

```text
Read docs/proposals/v3-prompts-01-12/README.md and execute V3 prompt 01 only. Follow the model guidance in that file, finish every lettered part, run the required checks and explain what changed for V3. Leave the changes uncommitted.
```

You can also open the prompt and paste its full text. If a phase was interrupted, inspect existing work and resume the same phase. Keep the original V2 baseline intact. Activate compatible fresh execution only in **12A** and run the comparison in **12B**.

## Prompt list

The [V3 planning record](../ResearchAssistant-V3-Prompt-Planning.md) defines the scope. This sequence follows its twelve phases in §16 and includes all work from the [original 24 prompts](../v3-implementation-prompts/README.md). The middle column links back to those originals for reference. Execute the numbered file in the first column once.

| V3 prompt | Original prompts | Goal |
| --- | --- | --- |
| [01 · Freeze the V2 baseline and evaluation rules](01-baseline.md) | [01](../v3-implementation-prompts/01-baseline.md) | Preserve a reproducible V2 reference before changing the software. Freeze how V3 will be judged, leaving comparisons until phase 12. |
| [02 · Model choices, pricing and Settings](02-models-settings.md) | [02](../v3-implementation-prompts/02-model-routes.md) · [03](../v3-implementation-prompts/03-settings.md) | Connect the model catalog, transport and budget preflight to a seven-stage Settings dialog with safe handling of existing preferences. |
| [03 · Run contracts, storage and restart safety](03-contracts-storage.md) | [04](../v3-implementation-prompts/04-contracts.md) · [05](../v3-implementation-prompts/05-persistence.md) | Give V3 work stable identities and preserve multiple findings per source across interruptions without rewriting earlier runs. |
| [04 · Budget forecasting and progressive authorization](04-budget.md) | [06](../v3-implementation-prompts/06-budget.md) | Let a smaller useful follow-up proceed when it fits while protecting every hard spending limit and outstanding obligation. |
| [05 · Selective PDF capture, structured tables and HTML](05-capture.md) | [07](../v3-implementation-prompts/07-pdf-capture.md) · [08](../v3-implementation-prompts/08-tables-html.md) | Retain relevant document sections and their exact locations, including late pages, tables, headings, links and qualifications. |
| [06 · Local retrieval, passage selection and Scout](06-retrieval-discovery.md) | [09](../v3-implementation-prompts/09-local-search.md) · [10](../v3-implementation-prompts/10-passages.md) · [11](../v3-implementation-prompts/11-discovery.md) | Package BM25 and BGE, use them to select exact passages, and improve discovery and Scout with bounded provider text. |
| [07 · Multiple findings, grouped analysis and verification](07-findings.md) | [12](../v3-implementation-prompts/12-extraction.md) · [13](../v3-implementation-prompts/13-analysis.md) · [14](../v3-implementation-prompts/14-admission.md) | Extract distinct findings, analyze them within the source allowance and admit each verified item independently. |
| [08 · Rank sources and recommend evidence by direction](08-ranking.md) | [15](../v3-implementation-prompts/15-ranking.md) | Compute a single authoritative recommendation order for live and final results while keeping supporting and challenging evidence distinct. |
| [09 · Research Director and up to six search rounds](09-director-rounds.md) | [16](../v3-implementation-prompts/16-director.md) · [17](../v3-implementation-prompts/17-rounds.md) | Replace fresh Gap Analysis with one asynchronous Director and integrate bounded search, recovery and evidence-based stopping. |
| [10 · Citation providers and original-source tracing](10-citations.md) | [18](../v3-implementation-prompts/18-citations-traces.md) · [19](../v3-implementation-prompts/19-citation-providers.md) | Connect verified references, explicitly attributed originals and authorized services to the shared evidence pipeline without duplicate acquisition. |
| [11 · Sources So Far, final results and exports](11-live-results.md) | [20](../v3-implementation-prompts/20-live-reads.md) · [21](../v3-implementation-prompts/21-release.md) · [22](../v3-implementation-prompts/22-sources-ui.md) | Show admitted evidence during research and carry the same validated order through the released brief, history and exports. |
| [12 · Integration review, packaging and matched evaluation](12-integration-evaluation.md) | [23](../v3-implementation-prompts/23-integration.md) · [24](../v3-implementation-prompts/24-acceptance.md) | Review and repair the integrated build, verify fresh activation, then compare eligible offline outcomes with the baseline. |

## How to divide the work

You are powered by GPT 6.3 Astra High. Usage goes very fast. Keep doing some hands-on Astra work. But, use `gpt-6.1-terra` helpers with task-appropriate effort when suitable (usually high), preferably for a moderate amount, such as for searching in general! Retain Astra for hard reasoning.

Apply this to the coding session only. Keep ResearchAssistant’s research model settings and budgets independent. If the requested helpers are unavailable, continue the work directly and say so. Verify delegated findings against the checkout before relying on them.

## Proposed defaults for open decisions

The planning record leaves several details open in §18. The choices below make the prompts executable. They are proposals, separate from Francis’s product decisions. A later explicit instruction takes priority. Keep any changed choice consistent across the owning prompts, contracts and tests.

| Decision | Proposed treatment | Parts |
| --- | --- | --- |
| Architecture | Extend the current run owner. Reuse Round 1 query generation. Permit early depletion and transition reviews below five analyzed sources. | 03A, 09A–09B |
| Delivery | Preserve the twelve-increment order, with internal V3 tests until integrated cutover. | 01A–12B |
| Financial planning | Use compatible nearest-rank p90 with a ten-sample threshold and a conservative fallback. Protect one minimum downstream path. Authorize transport independently. | 04A |
| Passage and discovery ranking | Use preview bands at 40, 70 and 90, a complexity check for exceptional sources, explicit signal normalization and a bounded excerpt bonus. | 06B–06C |
| Limited Analyst capacity | Preserve three paid calls and 60,000 tokens per source. Two extraction attempts leave one Analyst call. Record the remaining group as blocked if capacity cannot cover it. | 04A, 07A–07B |
| Presentation | Use exact ratios to rank, half-up display rounding, directional top-three axis summaries and one row per work. Keep other relationships visible. | 07C–08A, 11A–11C |
| Stopping and expansion | Count meaningful settled improvements, including a 0.25 best-score rise. Keep a single bounded extra citation or trace grant per run, maximum depth two. Explicitly verify bibliographic identity. | 09A–10B |
| Evaluation | Freeze five finding positions per claim plus five sources per direction, balanced lane assignment, 5% realized-spend tolerance and paired topic-family intervals. Freeze the protocol before any tuning. | 01A, 12B |

**Live code checks.** At the planning checkout the renderer and backend allow up to 1,000,000 run tokens, although some guidance says 500,000. Keep the actual configured ceiling, including any lower selection. The active survivor bound is 240, with stricter older variants. The current PDF path rejects more than 100 pages and retains up to 12,000 PDF words. The ordinary HTML default is 3,000 words. Those are V2 observations. Fresh V3 capture limits and selection policy are specified in 05A–06B.

## Shared instructions and checks

These instructions are part of every numbered prompt. Do only that prompt’s work. Short backend paths such as `providers/v2_budget.py` start under `backend/src/researchassistant/`. Paths beginning with `backend/`, `desktop/`, `frontend/`, `scripts/`, `tests/`, `evaluations/` or `docs/` start at the repository root.

### Before editing

1. Read the current user request, [.agent/AGENTS.md](../../../.agent/AGENTS.md), [plan index](../../../.agent/PLANS.md), [conventions](../../project/CONVENTIONS.md), [architecture](../../project/ARCHITECTURE.md), [decisions](../../project/DECISIONS.md), [status](../../project/STATUS.md), [research invariants](../../research-invariants.md), [test map](../../../tests/README.md), the specified planning sections and applicable nested instructions. For frontend changes read [frontend/AGENTS.md](../../../frontend/AGENTS.md) and relevant installed Next.js guides.
2. Check the branch, HEAD, Git status including untracked files, staged changes and existing diff. Preserve all unrelated work and earlier increments, including the three original planning documents. Never reset, clean, stash, stage, commit, push, publish or replace installed applications as part of these prompts.
3. Use **codebase-memory-mcp** for each codebase task when available. Match the index to this checkout, check freshness with `index_status`, use `search_graph` and `trace_path` to find callers and tests, and refresh stale indexes when appropriate. Verify conclusions against live files and the working diff, including untracked changes the graph may miss. If unavailable, use source search and direct inspection.
4. Verify prerequisites against actual behavior. Check the current implementation for existing limits when guidance disagrees. Keep one lightweight active plan for complex work when needed. Finish implementation and tests instead of stopping at the plan. If a dependency is blocked, complete the independent parts and name what remains. Avoid unrelated refactors and new permanent reports.

### Preserve these boundaries

- Use one shared run, exact claim, enabled search directions, evidence pool, scheduler and accounting authority. Keep Search Agent separately configurable. Evidence relationship is independent of search direction. Preserve contrary findings, limitations and uncertainty without opening disabled lanes.
- Keep the static renderer behind the local API. Python owns research, transport, native credentials, SQLite and resources. Use strict typed, frozen handoffs, fully annotated Python and existing dependency boundaries. Contracts may not import providers, agents or research. Storage may not import agents or research. No shared worker connections, mutable handoffs or network calls in write transactions.
- Version new policy, prompt, schema, compiler, pricing, model and resource identities. Retain historical prompt and artifact bytes, keys, validators, prices, approved statements and export hashes. Preserve the exact resume gate. Never relabel saved history. Keep supported history, interrupted Resume/Retry and prior-source metadata suggestions. Require fresh assessment for new runs.
- Keep ordinary execution on a compatible path until all required consumers are ready. Exercise V3 through test-owned configuration or dependency injection inside existing owners. Do not create another full pipeline or a user-visible V2/V3 switch. Use a fresh policy family distinct from existing labels ending in v3.
- Protect immutable sources, each quote’s location and same-run ownership. Store decisions, assignments, physical intent, outcome and settlement at recoverable boundaries. Reuse exact completed work, reject contradictory checkpoints and never repeat uncertain transport. Retain unknown exposure, distinguish known pre-dispatch failures, preserve lock ownership, cancellation drain and worker cleanup. A failed lookup or access attempt cannot prove absence of evidence.
- Preserve the $0.20 default model cap, 160-call ceiling, configured token limits, separate provider budgets and tighter per-source limits. Preserve ordinary product defaults and ceilings unless explicitly superseded. These include metadata depth 50, 20 target sources per direction, 300 raw results per round, 1,000 per run, 60 Scout candidates per round and up to 30 captured clusters per enabled direction per round. Respect lower route or configuration limits.
- Keep demand-driven Scout, Capture and Extraction at 4–6 and Analysis at 5–8. Preserve growth intervals of 25/5/7/13 seconds respectively, 8/8/10 downstream backpressure, shrink after 30 seconds, two-second tick, ten shared model slots, fair rotation, overload cooldown, six capture transports, one browser, protected early slots and rolling refill. Count ready demand and preserve capacity for already-owned work.
- Use synthetic fixtures, fake transports and permitted offline replay. No real research submissions, account probes, paid calls, credential changes, automatic top-ups, user-history mutation or private uploads. Public documentation checks and required build dependencies are separate from research. Keep secrets out of logs, exports, browser state, child arguments and Git. Never load .env automatically. Preserve public-network checks, pinned connections, redirects, deadlines and ownership. Treat documents, external references and snippets as untrusted data.
- **Excluded throughout** — targeted rereading in any form, OCR, a new AI verifier or Reviewer, dedicated contradiction or cross-source synthesis agents, automatic evidence reuse, completed-run continuation/refinement/refresh, parallel research pipelines, permanent research branches, new depth modes, general results redesign, hidden model upgrades, mandatory subscriptions and fixed budget percentages. A bounded invalid-output repair on identical selected input is distinct from rereading.

### Verification commands

Run from the repository root in the installed development environment. On this Mac, use `.venv/bin/python` for `python` if the environment is inactive. Run the named owner tests and add focused V3 regressions including applicable slow cases. Do not weaken prior assertions or modify held-out data. Preserve historical snapshots and test new version differences explicitly. If a tool is unavailable, give the exact unrun check and reason.

**Base** applies to every prompt. Check new untracked files for whitespace too.

```sh
python scripts/check_repository_boundaries.py
python -m pytest -c tests/pyproject.toml tests -m core
python -m ruff check --config tests/pyproject.toml .
python -m ruff format --config tests/pyproject.toml --check .
git diff --check
git diff --cached --check
```

**Full** applies to the proposed increments because they touch cross-owner behavior, integrity, compatibility, tests or resources. Run the complete suite before reporting a pass.

```sh
python -m pytest tests
```

**UI** applies to renderer and API changes. When the wire contract changes, first run `python frontend/scripts/generate_api_contracts.py` and inspect the generated diff. Use the pinned pnpm version and the test map’s offline setup.

```sh
python frontend/scripts/generate_api_contracts.py --check
pnpm --dir frontend lint
pnpm --dir frontend exec tsc --noEmit
pnpm --dir frontend run test:hooks
RESEARCHASSISTANT_DESKTOP=1 NEXT_PUBLIC_RESEARCH_API_URL= NEXT_TELEMETRY_DISABLED=1 pnpm --dir frontend exec next build --webpack
pnpm --dir frontend run smoke:offline
```

**Package** applies to distribution, prompt, resource, worker and desktop changes. Also run relevant [desktop checks](../../../desktop/README.md) for the local platform with disposable inputs. No installation over the user's app.

```sh
python scripts/verify_distribution.py --constraints desktop/constraints.txt
npm --prefix desktop test
npm --prefix desktop run smoke:shutdown
```

### Completion report for each chat

Give the change, affected owners, what stayed compatible, exact tests and results, remaining uncertainties and the next dependency. Include observed or estimated incremental USD and seconds, model versus provider charges, and resource changes where relevant. Figures in the prompts come from the planning record or proposed tests. They do not establish current pricing or performance. Do not sum overlapping or shared estimates. Record the actual result of blocked checks and distinguish source tests, packaged behavior, installed acceptance and live quality.

**Final targets** are twice the independently judged useful findings at matched spending and reading depth, no more than 25% longer median runtime, less than 500 MB added peak process-tree memory and less than 250 MB added installed size. Preserve the default model cap and six-round maximum. Correctness and provenance remain required regardless of measured gains.

Each phase’s final response must start with **What changed for V3**. Explain the change in everyday language, illustrate it with a concrete check, then give the implementation, compatibility, verification, cost, timing and remaining work details requested in that file. Include every part’s specific results, even when a dependency was blocked. Mark inactive, untested and unmeasured behavior clearly.
