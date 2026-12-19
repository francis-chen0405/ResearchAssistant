# 21 · Reconcile final evidence, history and exports

Implement V3 terminal reconciliation, immutable release and all supported read-only export paths. Work in the existing ResearchAssistant checkout. Complete this increment and its tests, then stop. Leave changes uncommitted.

Read the **shared instructions and checks** in `docs/proposals/v3-implementation-prompts/README.md` and §§2, 5–6, 11–13, 15 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Apply them to this prompt. Preserve earlier work. No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

**Prerequisites** — 14–20 provide admissions, ranking, settled actions, gap and spend records, live ordering and read-only APIs. Use the existing deterministic synthesis and release architecture.

**Start here** — `agents/v2_final_output.py`, `agents/v2_post_analysis.py`, `evidence/synthesizer.py`, `evidence/renderer.py`, `evidence/released_output.py`, `evidence/historical_render.py`, `evidence/report_presentation.py`, `evidence/brief_export.py`, `evidence/pdf_render.py`, `api/application_services/result_reads.py`, `api/live_history.py`, `runtime/cli.py`.

## Work

1. Reconcile all dispatched work, consumed authorizations, group and source dispositions, late findings, remaining material gaps and stop reasons against settled records. Keep service failure, unknown usage, partial coverage, budget exhaustion and strategic stop distinct. Apply existing release eligibility and cancellation rules. Never infer sufficiency from a search stopping or a source count. Reject premature aggregate completion.
2. Reuse 14 and 15 for every released claim, quote, order and directional recommendation. Validate exact claim/run, snapshot/hash/locations, roles and order, relationship, qualifications, evidence IDs, source and study counts. Keep ranked sources with nested findings and distinguish provisional suggestions. Publish final order, policy, release text, evidence bindings, validation and hashes atomically with terminal identity. Keep deterministic templates and approved connectives. No new model call.
3. Extend status, history, inspection, source trails, filters, result projection, CLI and Markdown, PDF and Word exports. Reproduce the immutable published order and text from one validated read-only snapshot. Verify hashes before return, close reads before layout, preserve distinct quote boundaries and meaningful page/section/cell labels. Preserve safe handling of unavailable glyphs, invalid XML and missing fields. Keep historical wording, validators, omissions and hashes identical.
4. On restart validate a committed release before restoring a missing terminal state. Never issue research for a read, a failed export or a cached result. A still-running or cancelled run can expose validated live evidence without a released brief.

## Acceptance cases

- Reconstruct a six-round mixed-direction run with a partially analyzed report, withheld number, two group outcomes, repeated study, conflicting attribution, empty direction and incomplete gap. Match final and last settled live order, scores, IDs and counts.
- Tamper with one quote role, source, relationship, rank, claim binding or hash. Prevent unsafe release and export. Test interruption immediately before and after atomic publication and replacement of an imported database.
- Verify Markdown text, PDF page breaks and exact quoted spans, DOCX content and escaping, legacy reconstruction, CLI labels, no-release and no-evidence cases. Preserve historical bytes and metadata.

## Verification and handoff

Run the starting tests below and all new cases. Also run the Base, Full, UI and Package checks in the README, including relevant slow cases.

```sh
python -m pytest tests/test_v2_phase11_final_output.py \
  tests/test_saved_result_integrity.py \
  tests/test_historical_reads_phase3.py \
  tests/test_mvp8_exports.py \
  tests/test_pdf_exports_phase3.py \
  tests/test_docx_exports.py \
  tests/test_v2_resume_integrity.py \
  tests/test_relationship_rendering_review.py
```

**Cost and elapsed time** — $0 additional API charges. Measure reconciliation, validation and each export in seconds, separating file layout from research elapsed time.

**Hand off** — Give prompts 22–24 the release identity, cross-format parity fixture, terminal-state map and any layout limitations. Report actual checks, limits, failures and unmeasured items.
