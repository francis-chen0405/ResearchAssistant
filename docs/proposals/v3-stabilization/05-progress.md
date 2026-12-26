# 05 · Simplify research progress and verify the integrated result

Polish the existing V3 progress screen. Preserve the final results layout, historical runs, Sources So Far ordering and research behavior. Read frontend/AGENTS.md and the relevant installed Next.js guidance before editing.

## How to divide the work

Lead this coding session with **GPT-6.3 Astra Light**. Use `gpt-6.1-terra` helpers at **Medium** effort. Delegate metric tracing, fixture preparation and focused renderer tests. Own the progress layout, wording, state semantics and final visual review.

Verify delegated findings against the checkout and review all edits. If helpers are unavailable, continue directly and disclose the limitation. Keep these choices separate from ResearchAssistant’s own models, routing and budgets.

## CI compatibility

Preserve the generated contract import in desktop/audit-api-smoke.cjs. If the API client changes, check that harness alongside affected hooks. Keep historical V2 fixtures explicit and use V3 snapshots for the new UI. Preserve saved resume settings and unavailable states.

## Implementation

1. Inspect frontend/features/research/progress.tsx, ranked-sources.tsx, phases.ts, use-research.ts, the shared model usage disclosure and backend api/live_progress.py. Check every consumer of ResearchCounts before changing it. Capture the current screen with offline fixtures.
2. Lead with the claim, plain-language activity, elapsed time, current round when known and Cancel. Show sources found, sources analyzed and verified findings once. Use the authoritative distinct-work and analyzed-source counts. Keep captures distinct from completed analysis. Show known model spend and configured cap prominently, with an explicit indication when usage is incomplete. Keep provider charges separate.
3. Move actions, attempts, pending groups, screened references, detailed balances and unresolved usage into accessible, collapsed details. Use readable labels and units, preserving diagnostic access. Replace raw internal identifiers and enum strings in ordinary progress and live source text with meaningful labels. Preserve exact source and quotation content.
4. Represent parallel and repeated work honestly. Avoid marking earlier phases complete based only on the latest started task. Use an indeterminate state when progress cannot be quantified. Distinguish waiting, reconnecting, cancellation, interrupted work, release and failure. Preserve the last confirmed data during disconnects.
5. Keep Analyzed and Promising, recommendations, audit access, quote copying, stable focus and scroll, interaction holds, and sequential abortable polling. Avoid extra requests. Ensure the screen remains usable at narrow widths, with long claims, keyboard navigation, reduced motion and both themes.

## Verification and handoff

Use frontend/scripts/hook-regressions.test.cjs and the existing offline renderer harness. Exercise startup, parallel tasks, follow-up rounds, unknown cost, reconnect, cancellation, completion and a historical V2 run. Inspect actual narrow and wide renders. Verify no duplicate counts, misleading completion, stale updates, lost selection or overlapping same-stream polls. Report screenshots or concrete observations and any missing coverage.

When phases 01–04 are available, summarize their measured results alongside this UI check. Re-run only affected integration cases. Separate synthetic storage performance, packaged measurements and matched V2 comparisons. Keep the 1.25× median runtime target untested unless eligible matched timings exist. List unresolved release blockers and the next smallest verification needed.

## Working agreement

Work in the existing ResearchAssistant checkout. Implement only this prompt, verify it and stop. Read .agent/AGENTS.md, docs/project/{CONVENTIONS,ARCHITECTURE,DECISIONS,STATUS}.md and tests/README.md. Resolve short backend paths under backend/src/researchassistant/. Inspect the working tree including untracked inputs and preserve earlier edits. Follow current code when historical plans disagree. Update existing project records only where behavior or limitations change.

Use disposable synthetic data and offline doubles. No personal databases, saved credentials, live research, paid calls, pricing changes, app replacement, publishing, commits or pushes. Preserve the default $0.20 model cap, six-round limit, evidence integrity, history and resume protections. Run minimal targeted tests. Leave full-suite execution to CI unless explicitly requested. Keep unrelated changes separate and propose small commit boundaries in the handoff.

Report what changed, exact commands and outcomes, measured versus untested targets, remaining risks and the next phase's prerequisites. Fix in-scope failures before stopping. Never claim a pass from unavailable measurements.
