# Phase 06 handoff

## Result

The [comparison report](../benchmarks/v3-phase06-report/report.md) and its
[JSON](../benchmarks/v3-phase06-report/report.json) mark matched research quality,
spending and live performance **untested**. No independently sealed panel,
eligible matched runs or blinded human judgments were available. No live
providers were called.

The [production smoke artifact](../benchmarks/v3-phase06-offline-smoke.json)
records a shared synthetic claim and five authored records. Both arms released.
V2 used 13 model calls, 3 searches and 5 captures. V3 used 16 model calls,
1 search and 5 captures, including one synthesis and one review call. Each final
call recorded 200 simulated tokens and $0.0001. Pipeline times were 1.57 s and
2.97 s respectively. The adapters and controls differ,
and these single runs exclude process startup. They cannot establish a speed,
cost or research-quality advantage. The V3 reviewer response was authored.

The seven fault probes exercised literal checks and authored review responses.
Semantic reviewer accuracy remains unmeasured. Phase 04 timings in the report
are historical synthetic scheduling results.

## Verification

38 targeted tests passed, including signed-input tampering, duplicate and missing
positions, unknown spending, deterministic scoring, production smoke, finalization
and capture replay. Ruff and `git diff --check` passed. No full suite ran.

## Run later

From the repository root, use a new report directory.

```sh
.venv/bin/python -m evaluations.v3_phase06 --output /tmp/ra-phase06-report
PYTHONPATH=backend/src:. .venv/bin/python -m evaluations.v3_smoke
```

For independently reviewed inputs, follow the [custody guide](v3-phase06-custody.md).
It includes the signed-input command and required identities. Optional provider,
timing and competitor records follow the [diagnostic guide](v3-phase06-diagnostics.md).

Controlled live testing is reasonable once the independent panel, matched
provider access, verified controls and explicit spending authorization are ready.
Quick, Standard and Thorough runtime goals remain unverified.

## Files

- `evaluations/v3_comparison_v2.py`, `v3_scoring_v2.py`, `v3_quality_axes_v1.py`, `v3_private_inputs_v1.py`
- `evaluations/v3_diagnostics_v1.py`, `v3_review_probe_v1.py`, `v3_phase06.py`
- `evaluations/v3_smoke.py`, `v3_smoke_v2.py`, `v3_smoke_corpus.py`
- `tests/test_v3_comparison_v2.py`, `test_v3_diagnostics_v1.py`, `test_v3_quality_axes_v1.py`, `test_v3_review_probe_v1.py`, `test_v3_smoke.py`
- `docs/verification/v3-phase06-custody.md`, `v3-phase06-diagnostics.md`, `v3-phase06-handoff.md`
- `docs/benchmarks/v3-phase06-offline-smoke.json`, `v3-phase06-report/report.json`, `v3-phase06-report/report.md`

All Phase 06 files are uncommitted. Production code and frozen protocol files
were unchanged during Phase 06.
