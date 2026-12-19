# 07 · Select and capture relevant PDF pages

Implement bounded selective digital PDF capture and mapped omissions for V3. Work in the existing ResearchAssistant checkout. Complete this increment and its tests, then stop. Leave changes uncommitted.

Read the **shared instructions and checks** in `docs/proposals/v3-implementation-prompts/README.md` and §§2, 10–11, 15 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Apply them to this prompt. Preserve earlier work. No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

**Prerequisites** — 04–06 supply snapshot ownership, durable actions and budgets. Leave existing captures and their normalization versions readable.

**Start here** — `providers/config.py`, `providers/acquisition.py`, `providers/normalization.py`, `providers/pdf_worker.py`, `contracts/scraping.py`, `contracts/acquisition_capture.py`, `agents/v2_acquisition.py`, `research/source_preview.py`, `evidence/evidence_core.py`, `desktop/backend.py`.

## Work

1. Trace the current 100-page rejection, 12,000-word PDF ceiling, page allocation and worker response validators end to end. Implement a versioned policy for up to 150 fully captured pages and 100,000 retained words per document, whichever binds first. Keep tighter configured limits. Update parent/child payload checks, hash identity, snapshots, caches, Probe, read paths and any maximum serialized sizes coherently. Keep network, file, decompression, memory, CPU and absolute deadline protections.
2. Use pypdf inside the existing owned worker. Inspect bounded outlines, contents, headings and inexpensive clues. Prefer summary/abstract, exact-claim sections, results/comparisons, relevant tables/captions, methods/limitations, then useful references/appendices. When structure is absent, the proposed fallback reserves the opening and closing pages and distributes remaining slots evenly across the interior, breaking ties by page. Record the uncertainty. Bound even the prescan. Count any full-page extraction against the page budget, reuse its result and instrument those calls.
3. Emit text in original order with original page numbers, section and sentence anchors, source hash, unambiguous span ranges and every omitted interval/reason. Never bridge missing text. Retain readable portions of mixed files. An image-only file is unavailable for text, with no OCR or image inference. Preserve eligible alternate-copy recovery.
4. Freeze the claim-dependent selection policy and page map with the snapshot. Replay a completed worker result without recapture. Kill and reap on timeout or cancellation. A parser error is an access limitation.

## Acceptance cases

- Generate PDFs covering 149, 150, 151 and many more pages. Put key results on page 151 under a useful outline. Prove it can win a slot, and count at most 150 distinct fully extracted pages. Test the bounded fallback with no outline.
- Exercise 150 × 500 words and 150 × 800 words, exact word boundaries, extreme single pages, sparse pages, missing text, images, malformed content and forced timeout. Verify omissions, original locators and rejection of quotes crossing gaps.
- Reopen after checkpoint, compare input hashes, reject a swapped map and preserve older normalized captures.

## Verification and handoff

Run the starting tests below and all new cases. Also run the Base, Full and Package checks in the README, including relevant slow cases.

```sh
python -m pytest tests/test_pdf_substantive_capture.py \
  tests/test_pdf_worker_deadline.py \
  tests/test_v2_phase5_acquisition_probe.py \
  tests/test_mvp6_9_acquisition_configuration.py \
  tests/test_acquisition_usable_fallback.py \
  tests/test_public_source_transport.py
```

**Cost and elapsed time** — $0 local fees. The combined ordinary structured-capture estimate is 0.1–3 s extra, shared with 08. Report large-document peaks and worker cleanup separately.

**Hand off** — Give prompts 08–10 the exact page/span interface, page-work counters and omission fixtures. Report actual checks, limits, failures and unmeasured items.
