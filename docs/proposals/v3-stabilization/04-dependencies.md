# 04 · Verify the packaged retrieval dependencies

Audit NumPy, ONNX Runtime and Tokenizers together. Keep the working versions unless a tested change has a clear benefit. This phase can run independently of storage changes.

## How to divide the work

Lead this coding session with **GPT-6-Luna-Xhigh**. Use `gpt-6-luna` helpers at **High or Medium** effort. Delegate pin and wheel inventories at High and tracing packaging references at Medium. Own compatibility decisions, numerical comparisons and packaged verification.

Verify delegated findings against the checkout and review all edits. If helpers are unavailable, continue directly and disclose the limitation. Keep these choices separate from ResearchAssistant’s own models, routing and budgets.

## CI compatibility

Preserve desktop/smoke_support.py read_service_status and its /api/service route. Keep service diagnostics separate from the embedding check. Use tests/test_desktop_smoke_support.py if touching smoke helpers. Keep expensive native comparisons outside the default coverage suite.

## Implementation

1. Inspect backend/pyproject.toml, the retrieval manifest and reference vectors under backend/src/researchassistant/resources/retrieval/, common/retrieval.py, build scripts, locks and CI workflows. Identify supported Python versions, OS and architecture combinations. Check official release metadata, security notices and wheel availability before choosing a candidate.
2. Record the existing stack as a control. Compare it with a compatible candidate in separate disposable environments for Python 3.11 and 3.12. Leave the developer environment and installed app intact. Use public dependency downloads only as needed for setup. Disable networking for runtime tests.
3. Hold model and tokenizer assets, input passages and retrieval policy constant. Check vector dimensions, normalization, numerical drift against existing tolerances, passage ordering, selected text, offsets, ties and BM25 fallback. Include missing or incompatible resources. Investigate differences before updating any reference values.
4. Verify wheel, editable and frozen desktop behavior away from development dependencies. Measure equivalent installed trees and simultaneous full-process-tree peak memory during cold and warm retrieval. Separate candidate versus current V3 from total V3 versus matched V2. Require total added installed bytes below 250,000,000 and added peak RAM below 500,000,000 for the latter comparison.
5. If adopting a candidate, update pins, locks, manifest, runtime validation, resource identities, licenses and packaging checks together. Preserve historical identities and compatibility rejection on unsafe resume. Otherwise keep the pins and add a repeatable compatibility check for future upgrades.

## Verification and handoff

Use focused cases in tests/test_v3_passages.py, tests/test_v3_passage_checkpoint.py and tests/test_distribution_resources.py plus an offline packaged embedding smoke. Report versions, platforms actually exercised, resource deltas, retrieval parity and the keep-or-upgrade decision. Mark unavailable native builds and missing matched V2 observations untested. Do not treat wheel availability as a successful native launch.

## Working agreement

Work in the existing ResearchAssistant checkout. Implement only this prompt, verify it and stop. Read .agent/AGENTS.md, docs/project/{CONVENTIONS,ARCHITECTURE,DECISIONS,STATUS}.md and tests/README.md. Resolve short backend paths under backend/src/researchassistant/. Inspect the working tree including untracked inputs and preserve earlier edits. Follow current code when historical plans disagree. Update existing project records only where behavior or limitations change.

Use disposable synthetic data and offline doubles. No personal databases, saved credentials, live research, paid calls, pricing changes, app replacement, publishing, commits or pushes. Preserve the default $0.20 model cap, six-round limit, evidence integrity, history and resume protections. Run minimal targeted tests. Leave full-suite execution to CI unless explicitly requested. Keep unrelated changes separate and propose small commit boundaries in the handoff.

Report what changed, exact commands and outcomes, measured versus untested targets, remaining risks and the next phase's prerequisites. Fix in-scope failures before stopping. Never claim a pass from unavailable measurements.
