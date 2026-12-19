# ResearchAssistant V3 implementation prompts

**24 prompts in 12 increments** · December 12, 2026 · Planning checkout `6741019`

Start a Codex chat in the ResearchAssistant checkout and paste this line. Change only the two-digit number for the next chat.

```text
Read docs/proposals/v3-implementation-prompts/README.md and execute prompt 01 only. Follow its shared instructions, implement and verify the requested work, then leave the changes uncommitted for review.
```

The linked files below contain the full prompts. You can also paste any one of them into a chat that has this checkout. Keep the same working tree between chats. Each prompt hands its results to later steps. If a step was interrupted, use its number again and inspect saved progress first. The first step prepares the baseline. **Product activation is in 23 and comparative benchmarking is in 24.**

The [V3 planning record](../ResearchAssistant-V3-Prompt-Planning.md) controls feature scope. These instructions split §16 into smaller changes with separate tests for storage, retrieval, analysis, scheduling and display. They are future work orders. Their presence in the repo does not start implementation or authorize spending. The earlier handoff and original proposal are historical background.

## Prompt index

| §16 increment | Prompt | Main acceptance check |
| --- | --- | --- |
| 1 | [01 · Freeze the V2 baseline and scoring protocol](01-baseline.md) | Pin V2 inputs, source identities and the evaluation rules before edits. |
| 2 | [02 · Implement model choices, pricing and preflight](02-model-routes.md) | Exercise every selected route and reject unaffordable requests before transport. |
| 2 | [03 · Build the seven-stage Settings dialog](03-settings.md) | Persist model, reasoning, retrieval and independent citation choices. |
| 3 | [04 · Version run, action and evidence contracts](04-contracts.md) | Carry six rounds and stable evidence IDs without changing V2 meanings. |
| 3 | [05 · Persist multiple findings and restart checkpoints](05-persistence.md) | Resume a partially assessed source without losing or repeating work. |
| 4 | [06 · Forecast costs and authorize useful work progressively](06-budget.md) | Find the smallest useful affordable path and enforce every physical limit. |
| 5 | [07 · Select and capture relevant PDF pages](07-pdf-capture.md) | Retain relevant late pages with original locations and visible omissions. |
| 5 | [08 · Preserve table structure and readable webpages](08-tables-html.md) | Keep verifiable cells, headings, notes and links separate from reconstruction. |
| 6 | [09 · Package BM25 and a shared BGE runtime](09-local-search.md) | Ship both local search methods with a tested keyword fallback. |
| 6 | [10 · Select exact, claim-relevant passages](10-passages.md) | Fit exact passages and caveats into the real model input. |
| 6 | [11 · Improve provider excerpts, local ranking and Scout](11-discovery.md) | Use excerpts before and during Scout while keeping them out of evidence. |
| 7 | [12 · Extract distinct findings and verify quotation roles](12-extraction.md) | Isolate bad quotations without discarding other findings. |
| 7 | [13 · Analyze findings in restartable groups](13-analysis.md) | Process up to eight findings under one shared source allowance. |
| 7 | [14 · Admit and revalidate each finding deterministically](14-admission.md) | Apply the same deterministic checks at admission, display and release. |
| 8 | [15 · Rank admitted sources separately by direction](15-ranking.md) | Rank the best five eligible works in each direction with no shared-study penalty. |
| 9 | [16 · Replace fresh Gap Analysis with the Research Director](16-director.md) | Coalesce strategic reviews and prevent stale decisions from starting work. |
| 9 | [17 · Coordinate up to six rounds and bounded recovery](17-rounds.md) | Overlap eligible work, cap rounds at six and settle late evidence before stopping. |
| 10 | [18 · Connect local references and trace attributed originals](18-citations-traces.md) | Deduplicate citation and trace discoveries while retaining both origins. |
| 10 | [19 · Add independently authorized citation providers](19-citation-providers.md) | Verify each service and share limits across search and citation requests. |
| 11 | [20 · Serve ranked live evidence and progress safely](20-live-reads.md) | Return stable, paginated evidence and trustworthy progress counts. |
| 11 | [21 · Reconcile final evidence, history and exports](21-release.md) | Bind the final source order and exact quotations to the released brief. |
| 11 | [22 · Update Sources So Far and final Sources](22-sources-ui.md) | Keep Sources So Far usable during reordering and copying. |
| 12 | [23 · Review, integrate and verify the desktop build](23-integration.md) | Review the integrated build and switch fresh entry points together. |
| 12 | [24 · Run the matched offline evaluation and report limits](24-acceptance.md) | Measure matched outcomes and distinguish open targets from demonstrated gains. |

## Proposed defaults for open decisions

The planning record leaves several details open in §18. The choices below make the prompts executable. They are proposals, separate from Francis’s product decisions. A later explicit instruction takes priority. Keep any changed choice consistent across the owning prompts, contracts and tests.

| Decision | Proposed treatment | Owner |
| --- | --- | --- |
| Architecture | Extend the current run owner. Reuse Round 1 query generation. Permit early depletion and transition reviews below five analyzed sources. | 04, 16–17 |
| Delivery | Preserve the twelve-increment order, with internal V3 tests until integrated cutover. | 01–24 |
| Financial planning | Use compatible nearest-rank p90 with a ten-sample threshold and a conservative fallback. Protect one minimum downstream path. Authorize transport independently. | 06 |
| Passage and discovery ranking | Use preview bands at 40, 70 and 90, a complexity check for exceptional sources, explicit signal normalization and a bounded excerpt bonus. | 10–11 |
| Limited Analyst capacity | Preserve three paid calls and 60,000 tokens per source. Two extraction attempts leave one Analyst call. Record the remaining group as blocked if capacity cannot cover it. | 06, 12–13 |
| Presentation | Use exact ratios to rank, half-up display rounding, directional top-three axis summaries and one row per work. Keep other relationships visible. | 14–15, 20–22 |
| Stopping and expansion | Count meaningful settled improvements, including a 0.25 best-score rise. Keep a single bounded extra citation or trace grant per run, maximum depth two. Explicitly verify bibliographic identity. | 16–19 |
| Evaluation | Freeze five finding positions per claim plus five sources per direction, balanced lane assignment, 5% realized-spend tolerance and paired topic-family intervals. Freeze the protocol before any tuning. | 01, 24 |

**Live code checks.** At the planning checkout the renderer and backend allow up to 1,000,000 run tokens, although some guidance says 500,000. Keep the actual configured ceiling, including any lower selection. The active survivor bound is 240, with stricter older variants. The current PDF path rejects more than 100 pages and retains up to 12,000 PDF words. The ordinary HTML default is 3,000 words. Those are V2 observations. Fresh V3 capture limits and selection policy are specified in 07–10.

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
