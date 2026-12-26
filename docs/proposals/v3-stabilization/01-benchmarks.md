# 01 · Measure database cost as history and runs grow

Build and run a reproducible offline benchmark before changing production behavior. Keep it separate from the frozen V2 comparison and human quality evaluation.

## How to divide the work

Lead this coding session with **GPT-6.1 Terra High**. Use `gpt-6-luna` helpers at **High or XHigh** effort. Delegate fixture discovery and count assertions at High and tracing benchmark instrumentation across processes at XHigh. Own workload design, measurement isolation and interpretation.

Verify delegated findings against the checkout and review all edits. If helpers are unavailable, continue directly and disclose the limitation. Keep these choices separate from ResearchAssistant’s own models, routing and budgets.

## CI compatibility

Use tests/v3_cli_subprocess_driver.py as a reference for deterministic HTTP transports and network isolation. Confirm the measured path executes the real storage operations. Keep the extended matrix opt-in outside pytest discovery. CI should exercise a tiny deterministic fixture without timing thresholds.

## Implementation

1. Trace the real production composition from tests/test_v3_production_composition.py through storage/v3_transactions.py, storage/store_schema.py, api/live_service.py and api/application_services/v3_live.py. Inject deterministic provider doubles and disable outgoing traffic. Exercise real SQLite, journal, budget and status paths. Use a disposable directory with no argument that can select an existing database.
2. Generate schema-valid synthetic history with distinct completed runs, varied captures, findings, quotes and indexed relationships. Verify fixtures through the normal readers. Record actual file and WAL bytes, row counts and seed. Keep any padding-only diagnostic separate. Hold the active workload constant while changing unrelated history.
3. Vary history from fresh to 50, 200, 500 and 1,000 MB. Independently vary active journal depth near 10, 100, 500 and 1,000 valid events. Exercise 1, 3, 6 and 10 workers with visible polling on and off. Use one-factor sweeps plus a combined stress case. Respect production concurrency limits. Separate fresh-process and warm repeats and disclose OS cache limits.
4. Count database scans, provenance checks, events replayed and connections per operation. Time lock acquisition separately from lock holding, checkpoint reads, appends, reservations, settlement, status, changed and unchanged source pages, first finding and end-to-end execution. Include errors and timeouts. Exclude fixture setup. Use monotonic timing and keep instrumentation outside production defaults.
5. Provide quick and extended commands with machine-readable output including build identity, dirty diff fingerprint, environment, parameters, sample counts, median and nearest-rank p95. Include a comparison mode for identical workloads. Keep deterministic count assertions in CI and machine-dependent timings outside ordinary CI.

## Verification and handoff

Run the smallest production smoke and a fresh versus 200 MB pair now. Exercise at least two journal depths. Verify equal logical results and accounting across conditions. Test that instrumentation detects a deliberately repeated check. Supply reproduction commands, measurements and missing cells for phases 02 and 03. Preserve the baseline outside tracked source or supply an exact reproducible snapshot procedure including uncommitted inputs. Do not claim the 1.25× V2 target from synthetic timings.

## Working agreement

Work in the existing ResearchAssistant checkout. Implement only this prompt, verify it and stop. Read .agent/AGENTS.md, docs/project/{CONVENTIONS,ARCHITECTURE,DECISIONS,STATUS}.md and tests/README.md. Resolve short backend paths under backend/src/researchassistant/. Inspect the working tree including untracked inputs and preserve earlier edits. Follow current code when historical plans disagree. Update existing project records only where behavior or limitations change.

Use disposable synthetic data and offline doubles. No personal databases, saved credentials, live research, paid calls, pricing changes, app replacement, publishing, commits or pushes. Preserve the default $0.20 model cap, six-round limit, evidence integrity, history and resume protections. Run minimal targeted tests. Leave full-suite execution to CI unless explicitly requested. Keep unrelated changes separate and propose small commit boundaries in the handoff.

Report what changed, exact commands and outcomes, measured versus untested targets, remaining risks and the next phase's prerequisites. Fix in-scope failures before stopping. Never claim a pass from unavailable measurements.
