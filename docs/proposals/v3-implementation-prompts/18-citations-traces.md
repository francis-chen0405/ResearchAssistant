# 18 · Connect local references and trace attributed originals

Implement local citation nomination, exact original-source tracing and a shared, restartable pursuit ledger. Work in the existing ResearchAssistant checkout. Complete this increment and its tests, then stop. Leave changes uncommitted.

Read the **shared instructions and checks** in `docs/proposals/v3-implementation-prompts/README.md` and §§3, 5, 7–8, 10–12 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Apply them to this prompt. Preserve earlier work. No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

**Prerequisites** — 08–10, 12, 15 and 17 provide links, local retrieval, explicit pointers, assessed scores and shared action dispatch. Use provider doubles until 19.

**Start here** — `research/seed_expansion.py`, `common/discovery_identity.py`, `contracts/neighborhood.py`, `contracts/neighborhood_results.py`, `storage/neighborhood_store.py`, `evidence/paper_identity.py`, `agents/v2_extraction.py`, `agents/v2_discovery.py`, `agents/v2_acquisition.py`.

## Work

1. Link markers, DOIs, exact URLs and footnotes to mapped passages and bibliography entries in the current document. Preserve parent, original context, cited/citing/related relation, all stable identifiers and uncertainty. Screen at most 100 references per source locally. Do not fetch each reference or scan saved captures for clues.
2. A citation seed needs an actionable pointer or usable provider identity and qualifies when any one condition holds. Accept quality and relevance ≥4 on the same admitted finding, entailment ≥4 with identifiable references, highly relevant direct attribution, a plausible explicit material-gap match, or a valid Director request. Score candidates by claim relevance 35%, importance to cited passage 25%, gap utility 20%, credibility indicators 15%, novelty 5%. Use local signals, omit unavailable weights and renormalize. Prefer backward and forward opportunities over related works. Break ties by specific link context then stable identity. Citation count cannot establish quality or agreement.
3. Allow six automatic source investigations per run, up to three unique pursuits per seed across citation directions, and one automatic generation. A separately attributed trace permits up to two promising originals per document at one generation. Follow direct pointers. For optional academic resolution require an exact identifier with consistent metadata or exact normalized full title, matching first author and year, one unique record and no conflicting identifiers. Record ambiguous matches as unresolved. No dedicated web search, fuzzy title hunt or AI investigator.
4. The proposed ceiling permits one explicit Director grant per run for one additional citation or trace target from one identified parent, at a maximum total depth of two. Keep the 100-reference, recovery and all global/provider caps. No recursive grants. Deduplicate aliases before taking slots. For a dual-qualified candidate retain both origins, debit applicable distinct-target limits once each, and schedule only one acquisition. Cycles and duplicate nominations never reset counts. Freeze visits and quota decisions before dispatch.
5. Rejoin normal Scout, capture, selection, extraction and admission immediately. Preserve reporting sources, prefer an equivalently verified original for display with its own citation and flag material value/unit/scope/attribution discrepancies. No silent quote swaps, penalties or new cross-source agent.

## Acceptance cases

- Verify each nomination condition independently, including a negative case with quality and relevance on different findings. Test references 100/101, seeds 6/7, targets 3/4 and traces 2/3. A→B→A must stop. A→B→C requires the one valid grant.
- Reconcile DOI, URL and provider aliases across search, citation and trace. Restart between quota debit and acquisition. Prove one capture, both parent links and no duplicate charge.
- Withhold two plausible title matches. Retain a reporting source and its original with different denominators and no score change.

## Verification and handoff

Run the starting tests below and all new cases. Also run the Base and Full checks in the README, including relevant slow cases.

```sh
python -m pytest tests/test_seed_expansion_limits.py \
  tests/test_seed_expansion_review.py \
  tests/test_seed_expansion_runtime.py \
  tests/test_exact_body_mirrors.py \
  tests/test_study_lineage.py \
  tests/test_graph_neighbor_adaptive_handoffs.py
```

**Cost and elapsed time** — Local matching costs $0 in API fees. Straightforward trace resolution is estimated at 0.1–3 s before normal processing. Provider and downstream costs are separate. Automatic citation pursuits cannot exceed 18.

**Hand off** — Give prompt 19 the typed lookup and pursuit interfaces, identity threshold, quota ledger and skip-reason vocabulary. Report actual checks, limits, failures and unmeasured items.
