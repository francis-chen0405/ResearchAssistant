# 09 · Package BM25 and a shared BGE runtime

Build the offline lexical and semantic retrieval engine used by passages, discovery and references. Work in the existing ResearchAssistant checkout. Complete this increment and its tests, then stop. Leave changes uncommitted.

Read the **shared instructions and checks** in `docs/proposals/v3-implementation-prompts/README.md` and §§1, 4, 7, 9–10, 15, 17 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Apply them to this prompt. Preserve earlier work. No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

**Prerequisites** — 03–08 define semantic preferences, frozen identity, resource budgets and normalized inputs. Both retrieval methods belong in the first implementation.

**Start here** — `common/resources.py`, `research/pipeline_compatibility.py`, `providers/run_scheduler.py`, `api/live_service.py`, `runtime/application_runtime.py`, `backend/pyproject.toml`, `backend/requirements.txt`, `desktop/build.py`, `desktop/constraints.txt`, `scripts/verify_distribution.py`.

## Work

1. Use temporary SQLite FTS5 BM25 and BAAI/bge-small-en-v1.5 with ONNX Runtime. Verify the specific export, weights, tokenizer, license/redistribution, quantization and target platform from authoritative public sources. Prefer a validated quantized CPU build for Apple Silicon. Pin artifact hashes, revision, input formatting, pooling, normalization, maximum sequence length, tokenizer and runtime. Add a reproducible build-time resource step and notices, without a training stack, developer cache requirement, manual installation, first-run download or hosted embedding API.
2. Load at most one shared session per active research process. Implement bounded queued batches, cancellation, resource cleanup, backpressure, thread limits and within-run embedding reuse keyed by exact input and model identity. Use a single owner for each SQLite connection, private ephemeral indexes and bounded caches. Avoid simultaneous models per worker and duplicate unbounded document copies.
3. Verify offline FTS capability at startup. When semantics are disabled or unavailable use keyword retrieval and return a reason. If neither method works, surface a typed failure and keep other work safe. Missing or corrupt required build assets must fail package verification even if runtime fallback works. If distribution rights or a genuine artifact remain unavailable, complete the implementation and fixture path, report the unresolved shipping gate and never invent a checksum.
4. Bind the effective mode to a retrieval checkpoint. Reuse completed results after restart. Do not reinterpret a frozen selection if local capability changes. Rebuild disposable indexes only from owned immutable inputs and compatible versions. Clean temporary files on completion, error and cancellation.

## Acceptance cases

- Run FTS and a real pinned packaged embedding smoke offline in an unrelated directory. Validate dimensions, finite output, tokenizer behavior, query versus passage formatting and a fixed reference vector within declared tolerance. Label any doubles explicitly.
- Start competing Scout, passage and citation jobs. Assert one load, bounded batches, cache isolation across runs and no orphan files on abort. Exercise disabled semantics, missing FTS, corrupt weights, tokenizer drift and incompatible resume.
- Measure cold/warm startup, peak memory and installed footprint including shared native libraries without counting them twice. Leave comparative model benchmarking to 24.

## Verification and handoff

Run the starting tests below and all new cases. Also run the Base, Full and Package checks in the README, including relevant slow cases.

```sh
python -m pytest tests/test_distribution_resources.py \
  tests/test_repository_boundaries.py \
  tests/test_run_scheduler.py \
  tests/test_desktop_shutdown.py \
  tests/test_v2_resume_integrity.py
```

**Cost and elapsed time** — $0 embedding API fees. 0.2–3 s per ordinary source is the combined estimate for 09–10. The earlier 34 MB figure covers weights only. Track the complete <250 MB installed and <500 MB peak RAM deltas.

**Hand off** — Give prompts 10, 11 and 18 a callable offline interface, resource manifest, diagnostics and measured platform limitations. Report actual checks, limits, failures and unmeasured items.
