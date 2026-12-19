# V3 prompt 05 · Selective PDF capture, structured tables and HTML

Retain relevant document sections and their exact locations, including late pages, tables, headings, links and qualifications.

Work in the existing ResearchAssistant checkout. Execute only phase 05. Complete parts 05A and 05B in order as one assignment. Carry each part’s results into the next and give one final response after all parts. Implement and verify the work, preserve earlier changes and leave it uncommitted for review.

## How to divide the work

You are powered by GPT 6.3 Astra High. Usage goes very fast. Keep doing some hands-on Astra work. But, use `gpt-6.1-terra` helpers with task-appropriate effort when suitable (usually high), preferably for a moderate amount, such as for searching in general! Retain Astra for hard reasoning.

Apply this to the coding session only. Keep ResearchAssistant’s research model settings and budgets independent. If the requested helpers are unavailable, continue the work directly and say so. Verify delegated findings against the checkout before relying on them.

## Before starting

Read the shared instructions and checks in `docs/proposals/v3-prompts-01-12/README.md` and §§2, 4–5, 8, 10–11, 15 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Follow the repository guidance linked there. Part numbers in this prompt belong to the 12-phase series. Short backend paths start under `backend/src/researchassistant/`.

No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

## 05A · Select and capture relevant PDF pages

Implement bounded selective digital PDF capture and mapped omissions for V3.

**Dependencies** — 03A–04A supply snapshot ownership, durable actions and budgets. Leave existing captures and their normalization versions readable.

**Start here** — `providers/config.py`, `providers/acquisition.py`, `providers/normalization.py`, `providers/pdf_worker.py`, `contracts/scraping.py`, `contracts/acquisition_capture.py`, `agents/v2_acquisition.py`, `research/source_preview.py`, `evidence/evidence_core.py`, `desktop/backend.py`.

### Work

1. Trace the current 100-page rejection, 12,000-word PDF ceiling, page allocation and worker response validators end to end. Implement a versioned policy for up to 150 fully captured pages and 100,000 retained words per document, whichever binds first. Keep tighter configured limits. Update parent/child payload checks, hash identity, snapshots, caches, Probe, read paths and any maximum serialized sizes coherently. Keep network, file, decompression, memory, CPU and absolute deadline protections.
2. Use pypdf inside the existing owned worker. Inspect bounded outlines, contents, headings and inexpensive clues. Prefer summary/abstract, exact-claim sections, results/comparisons, relevant tables/captions, methods/limitations, then useful references/appendices. When structure is absent, the proposed fallback reserves the opening and closing pages and distributes remaining slots evenly across the interior, breaking ties by page. Record the uncertainty. Bound even the prescan. Count any full-page extraction against the page budget, reuse its result and instrument those calls.
3. Emit text in original order with original page numbers, section and sentence anchors, source hash, unambiguous span ranges and every omitted interval/reason. Never bridge missing text. Retain readable portions of mixed files. An image-only file is unavailable for text, with no OCR or image inference. Preserve eligible alternate-copy recovery.
4. Freeze the claim-dependent selection policy and page map with the snapshot. Replay a completed worker result without recapture. Kill and reap on timeout or cancellation. A parser error is an access limitation.

### Acceptance cases

- Generate PDFs covering 149, 150, 151 and many more pages. Put key results on page 151 under a useful outline. Prove it can win a slot, and count at most 150 distinct fully extracted pages. Test the bounded fallback with no outline.
- Exercise 150 × 500 words and 150 × 800 words, exact word boundaries, extreme single pages, sparse pages, missing text, images, malformed content and forced timeout. Verify omissions, original locators and rejection of quotes crossing gaps.
- Reopen after checkpoint, compare input hashes, reject a swapped map and preserve older normalized captures.

### Focused checks

```sh
python -m pytest tests/test_pdf_substantive_capture.py \
  tests/test_pdf_worker_deadline.py \
  tests/test_v2_phase5_acquisition_probe.py \
  tests/test_mvp6_9_acquisition_configuration.py \
  tests/test_acquisition_usable_fallback.py \
  tests/test_public_source_transport.py
```

**Cost and elapsed time** — $0 local fees. The combined ordinary structured-capture estimate is 0.1–3 s extra, shared with 05B. Report large-document peaks and worker cleanup separately.

## 05B · Preserve table structure and readable webpages

Implement structured PDF tables and HTML capture while keeping verbatim spans independently verifiable.

**Dependencies** — 05A supplies the selected pages, snapshot identity and omission map. Use those boundaries for every additional parser.

**Start here** — `providers/normalization.py`, `providers/acquisition.py`, `providers/pdf_worker.py`, `providers/wigolo.py`, `contracts/scraping.py`, `evidence/evidence_core.py`, `research/source_preview.py`, `backend/pyproject.toml`, `backend/requirements.txt`, `desktop/constraints.txt`, `desktop/build.py`, `scripts/verify_distribution.py`.

### Work

1. Retain pypdf and add pinned pdfplumber plus required dependencies to the build. Verify public license, packaging and native compatibility during implementation. Use it on bounded selected table candidates within the owned worker. Avoid reprocessing the entire PDF or multiplying the page limit. Handle parser failures without losing independent readable prose.
2. Store table title, header hierarchy, row/column labels, values, units, currencies, time bases, notes, original page and cell positions where available. Separate structured interpretation from exactly mapped normalized text. Only reliable associations and independently verified original spans may support numeric evidence. A fabricated Markdown row, inferred header or reconstructed sequence cannot be quoted. Preserve ambiguity for merged cells, repeats and page breaks.
3. Trace both raw HTML and upstream converted Markdown. Keep headings, reading order, linked text and destinations, tables, lists, author/date and footnotes where present. Remove navigation, ads and boilerplate while keeping qualifying clauses and negative results. Apply 100,000 retained words and existing tighter safety limits. Record conversion losses and missing or truncated sections. Never reconstruct missing markup as observed fact.
4. Keep links as untrusted data with no automatic fetch. Preserve public-network and redirect checks. Bind structural sidecars to exact text, offsets, parser version and immutable source. Replay a complete sidecar and fail closed on substitution. Retain legacy normalization and snapshot semantics.

### Acceptance cases

- Generate a two-page table with a repeated heading, changed currency, denominator, negative value, time note and ambiguous merged cell. Confirm the safe number is locatable, ambiguous claims are withheld and reconstructed rows fail exact verification.
- Test a nested HTML table, heading, footnote backlink, navigation, missing closing tags, Unicode and conversion loss. Preserve an important limitation. Reject an unsafe redirected link and prove parsing initiates no network requests.
- Exercise worker timeout, corrupted structure, partial text, restart, missing packaged dependencies and offline parsing away from the checkout.

### Focused checks

```sh
python -m pytest tests/test_preview_structure_review.py \
  tests/test_report_extraction_review.py \
  tests/test_pdf_worker_deadline.py \
  tests/test_v2_phase5_acquisition_probe.py \
  tests/test_distribution_resources.py \
  tests/test_public_source_transport.py
```

**Cost and elapsed time** — $0 API fees. Expect roughly 0.01–0.2 s extra for ordinary HTML. Measure PDFs jointly with 05A, separating table-heavy cases and installed dependency bytes.

## Verify the complete phase

Run the focused tests above, new regressions and all relevant slow cases. Run the **Base, Full and Package** checks from the shared README against the combined changes. Recheck affected paths after fixes. Report actual results, failures, skipped checks, limits and anything unmeasured.

## Final response

Start with **What changed for V3**. Explain in plain English what you actually built or fixed, how it worked before, and what changes now. Give one concrete example from this prompt’s checks. Say whether users can see the change today or whether a later prompt still needs to connect it. If the work only prepared tests or a baseline, say what that enables and what stayed unchanged.

Explain what happened to the page 151 result and give an example of a table value that was safe to use or had to be withheld.

Include these details in the same response.

- **Implementation and compatibility** — Name the important files or components, what each does, the key decision you made and which existing behavior you preserved.
- **Verification** — Give the exact commands and outcomes, including failures, skips, unrun checks and reasons. Distinguish mocked tests, packaged behavior, installed behavior and live research.
- **Cost and time** — Separate measured values from estimates. Include model and provider costs in USD, elapsed seconds and relevant RAM or disk changes. Say what remains unknown.
- **Remaining work** — Identify limitations, assumptions, unresolved blockers and what the next prompt can safely rely on. Mention any unfinished part of this prompt explicitly. Do not claim a gain you did not verify.

### Phase-specific results to include

- **05A** — For 05B–06B, provide the exact page/span interface, page-work counters and omission fixtures.
- **05B** — For 06B, 07A, 07C and 10A, provide mapped cells, links, locators and explicit unknowns. Report packaging overhead.
