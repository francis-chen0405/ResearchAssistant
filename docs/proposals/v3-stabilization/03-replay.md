# 03 · Apply journal changes incrementally and reuse live projections

Build on phases 01–02. Preserve the append-only journal as the authority. Read storage/v3_transactions.py, v3_checkpoint.py, v3_projection.py, v3_recovery.py, providers/v3_budget.py, api/live_progress.py and api/application_services/v3_live.py.

## How to divide the work

Lead this coding session with **GPT-6.3 Astra Medium**. Use `gpt-6.1-terra` helpers at **High** effort. Delegate differential tests, projection tracing and independent review of failure paths. Own the replay algorithm, transaction and budget invariants, crash recovery and final integration.

Verify delegated findings against the checkout and review all edits. If helpers are unavailable, continue directly and disclose the limitation. Keep these choices separate from ResearchAssistant’s own models, routing and budgets.

## CI compatibility

Use relevant cases from tests/test_v3_cli_subprocess.py for interrupted resume, completed-resume rejection and budget rejection before transport. Verify a fresh process reconstructs the same state without sharing the cache. Preserve saved settings and unknown values covered by tests/test_v3_resume_projection.py.

## Part A · Journal and transactions

1. Profile detach, replay_snapshot, Replay.apply, checkpoint construction and projection checks. Keep an independent full-replay path for recovery and differential testing.
2. Maintain bounded validated state for each active run. Bind it to the verified database lifetime, executable identity and committed revision. Reconstruct from full history on cold start or lost trust. Verify contiguous revisions, hashes, canonical payloads, event keys, ownership and derived indexes when applying the tail. Detect altered prefixes or invalidate on untrusted changes.
3. Serialize revision and balance checks with the write. Reconcile competing writers against the committed head. Isolate pending mutations so rollback, failed commit or an exception cannot advance shared state. Publish only after successful commit. Rebuild safely after ambiguous outcomes. Preserve exactly-once receipts, unknown-start exposure, cancellation and terminal release rules. Never retry provider transport as part of recovery.
4. Bound memory and measure copying costs. Avoid replacing full replay with a full deep copy per event. Keep independent readers on coherent immutable views.

## Part B · Live reads

Reuse verified status and ranking work when all relevant inputs match. Include manifest state, cancellation, release identity, scope and pagination along with the journal revision. Ensure a changed status with an unchanged journal remains visible. Reject stale cursors. Keep damaged evidence withheld and release verification strict. Verify unchanged polls avoid replay and reranking. Evict state on worker exit and database replacement.

## Verification and handoff

Compare incremental and full outputs after every event in representative synthetic sequences, including mixed outcomes, duplicate receipts, concurrent reservations, rollback, crash before and after commit, restart, tampering, cancellation and release. Compare balances, findings, order and export hashes. Draw focused cases from tests/test_v3_budget.py, test_v3_restart.py, test_v3_rows.py and test_v3_live.py.

Run the phase 01 depth and contention sweeps plus the combined stress case. Target zero full replays per normal warm append or unchanged poll. Report events processed per append, p95 lock time, memory, failures and any remaining nonlinear costs. Recheck the 1 GB target. Keep journal changes and polling changes separately reviewable.

## Working agreement

Work in the existing ResearchAssistant checkout. Implement only this prompt, verify it and stop. Read .agent/AGENTS.md, docs/project/{CONVENTIONS,ARCHITECTURE,DECISIONS,STATUS}.md and tests/README.md. Resolve short backend paths under backend/src/researchassistant/. Inspect the working tree including untracked inputs and preserve earlier edits. Follow current code when historical plans disagree. Update existing project records only where behavior or limitations change.

Use disposable synthetic data and offline doubles. No personal databases, saved credentials, live research, paid calls, pricing changes, app replacement, publishing, commits or pushes. Preserve the default $0.20 model cap, six-round limit, evidence integrity, history and resume protections. Run minimal targeted tests. Leave full-suite execution to CI unless explicitly requested. Keep unrelated changes separate and propose small commit boundaries in the handoff.

Report what changed, exact commands and outcomes, measured versus untested targets, remaining risks and the next phase's prerequisites. Fix in-scope failures before stopping. Never claim a pass from unavailable measurements.
