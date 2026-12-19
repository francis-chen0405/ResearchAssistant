# 08 · Preserve table structure and readable webpages

Implement structured PDF tables and HTML capture while keeping verbatim spans independently verifiable. Work in the existing ResearchAssistant checkout. Complete this increment and its tests, then stop. Leave changes uncommitted.

Read the **shared instructions and checks** in `docs/proposals/v3-implementation-prompts/README.md` and §§4–5, 8, 10–11, 15 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Apply them to this prompt. Preserve earlier work. No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

**Prerequisites** — 07 supplies the selected pages, snapshot identity and omission map. Use those boundaries for every additional parser.

**Start here** — `providers/normalization.py`, `providers/acquisition.py`, `providers/pdf_worker.py`, `providers/wigolo.py`, `contracts/scraping.py`, `evidence/evidence_core.py`, `research/source_preview.py`, `backend/pyproject.toml`, `backend/requirements.txt`, `desktop/constraints.txt`, `desktop/build.py`, `scripts/verify_distribution.py`.

## Work

1. Retain pypdf and add pinned pdfplumber plus required dependencies to the build. Verify public license, packaging and native compatibility during implementation. Use it on bounded selected table candidates within the owned worker. Avoid reprocessing the entire PDF or multiplying the page limit. Handle parser failures without losing independent readable prose.
2. Store table title, header hierarchy, row/column labels, values, units, currencies, time bases, notes, original page and cell positions where available. Separate structured interpretation from exactly mapped normalized text. Only reliable associations and independently verified original spans may support numeric evidence. A fabricated Markdown row, inferred header or reconstructed sequence cannot be quoted. Preserve ambiguity for merged cells, repeats and page breaks.
3. Trace both raw HTML and upstream converted Markdown. Keep headings, reading order, linked text and destinations, tables, lists, author/date and footnotes where present. Remove navigation, ads and boilerplate while keeping qualifying clauses and negative results. Apply 100,000 retained words and existing tighter safety limits. Record conversion losses and missing or truncated sections. Never reconstruct missing markup as observed fact.
4. Keep links as untrusted data with no automatic fetch. Preserve public-network and redirect checks. Bind structural sidecars to exact text, offsets, parser version and immutable source. Replay a complete sidecar and fail closed on substitution. Retain legacy normalization and snapshot semantics.

## Acceptance cases

- Generate a two-page table with a repeated heading, changed currency, denominator, negative value, time note and ambiguous merged cell. Confirm the safe number is locatable, ambiguous claims are withheld and reconstructed rows fail exact verification.
- Test a nested HTML table, heading, footnote backlink, navigation, missing closing tags, Unicode and conversion loss. Preserve an important limitation. Reject an unsafe redirected link and prove parsing initiates no network requests.
- Exercise worker timeout, corrupted structure, partial text, restart, missing packaged dependencies and offline parsing away from the checkout.

## Verification and handoff

Run the starting tests below and all new cases. Also run the Base, Full and Package checks in the README, including relevant slow cases.

```sh
python -m pytest tests/test_preview_structure_review.py \
  tests/test_report_extraction_review.py \
  tests/test_pdf_worker_deadline.py \
  tests/test_v2_phase5_acquisition_probe.py \
  tests/test_distribution_resources.py \
  tests/test_public_source_transport.py
```

**Cost and elapsed time** — $0 API fees. Expect roughly 0.01–0.2 s extra for ordinary HTML. Measure PDFs jointly with 07, separating table-heavy cases and installed dependency bytes.

**Hand off** — Give prompts 10, 12, 14 and 18 mapped cells, links, locators and explicit unknowns. Report packaging overhead. Report actual checks, limits, failures and unmeasured items.
