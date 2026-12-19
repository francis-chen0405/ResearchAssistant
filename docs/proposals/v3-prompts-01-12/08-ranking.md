# V3 prompt 08 · Rank sources and recommend evidence by direction

Compute a single authoritative recommendation order for live and final results while keeping supporting and challenging evidence distinct.

Work in the existing ResearchAssistant checkout. Execute only phase 08. Complete part 08A and its checks as one assignment. Implement and verify the work, preserve earlier changes and leave it uncommitted for review.

## How to divide the work

You are powered by GPT 6.3 Astra High. Usage goes very fast. Keep doing some hands-on Astra work. But, use `gpt-6.1-terra` helpers with task-appropriate effort when suitable (usually high), preferably for a moderate amount, such as for searching in general! Retain Astra for hard reasoning.

Apply this to the coding session only. Keep ResearchAssistant’s research model settings and budgets independent. If the requested helpers are unavailable, continue the work directly and say so. Verify delegated findings against the checkout before relying on them.

## Before starting

Read the shared instructions and checks in `docs/proposals/v3-prompts-01-12/README.md` and §§5–6, 11, 13, 15, 18 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Follow the repository guidance linked there. Part numbers in this prompt belong to the 12-phase series. Short backend paths start under `backend/src/researchassistant/`.

No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

## 08A · Implementation

Build the authoritative source ranking and recommendation projection used by both live and released results.

**Dependencies** — 07B–07C supply assessed axes and admitted findings. Preserve provisional Source Selection history without giving it final ranking authority.

**Start here** — `agents/v2_source_selection.py`, `agents/v2_final_output.py`, `evidence/report_presentation.py`, `evidence/paper_identity.py`, `evidence/study_lineage.py`, `evidence/shared_data.py`, `evidence/source_display.py`, `contracts/model_evidence.py`, `api/application_services/evidence_projection.py`.

### Work

1. Use exact integer hundredths or Decimal for finding scores. In axis order, multiply entailment, evidence quality, relevance, directness and quotation usefulness by 40, 20, 25, 10 and 5, then divide by 100. Only admitted findings count. Separate assessed supporting and challenging relationships regardless of the search that found them. Exclude neutral and unresolved items from directional recommendations. Retain qualified evidence and warnings according to admission.
2. Within a source and direction, order by exact score, then higher entailment, higher quality, stable original location and finding ID. Take at most three, weighting 60, 25 and 15 divided by the weights present. Compare exact ratios by cross multiplication. Compute displayed source axes from the same top findings and weights. Store numerators and denominators. Display two decimals using half-up rounding only after sorting. Do not assign numeric scores to historical verbal labels.
3. Rank sources within each enabled direction by exact aggregate, then best finding score, best entailment, best quality and stable work ID. Mark up to five eligible works per direction. Proposed combined list sorts each work once by its strongest enabled directional aggregate with the same tie rules. Keep both rank/axis sets on mixed works. Put admitted context or opposite-only work without an enabled score after scored entries in stable order. Show actual relationship even when the search lane is disabled.
4. Keep all admitted findings nested, including fourth and later items. Suppress verified identical copies under existing strict rules. Flag shared or uncertain study relationships visibly. Never discount shared data, collapse similar titles, transfer provenance, or reward quantity, prestige or freshness. Recompute from durable facts on change and verify stored ranking identity on replay.

### Acceptance cases

- Axes (5,4,5,4,3) → 4.60. One 4.6 → 4.60. Scores 5 and 4 → 400/85 ≈ 4.705882. Scores 5,4,3,2 → 4.45. Confirm displayed axes reproduce the unrounded score before display rounding.
- Test equal displayed but unequal exact scores, ties at fifth, zero through six sources, one dual-ranked work, a strong challenge in a support-only run, a neutral finding and an all-fit skip.
- A shared trial receives no deduction. A verified mirror cannot multiply evidence. Out-of-order group completion and restart produce the same final order.

### Focused checks

```sh
python -m pytest tests/test_study_lineage.py \
  tests/test_exact_body_mirrors.py \
  tests/test_result_display_projection.py \
  tests/test_v2_evidence_display.py \
  tests/test_v2_phase8_source_selection.py \
  tests/test_relationship_rendering_review.py
```

**Cost and elapsed time** — $0 extra model charges. Target under 0.1 s for an ordinary recomputation. Count scoring output in 07B only.

## Verify the complete phase

Run the focused tests above, new regressions and all relevant slow cases. Run the **Base and Full** checks from the shared README against the combined changes. Recheck affected paths after fixes. Report actual results, failures, skipped checks, limits and anything unmeasured.

## Final response

Start with **What changed for V3**. Explain in plain English what you actually built or fixed, how it worked before, and what changes now. Give one concrete example from this prompt’s checks. Say whether users can see the change today or whether a later prompt still needs to connect it. If the work only prepared tests or a baseline, say what that enables and what stayed unchanged.

Show one worked score from the tests and explain how a mixed-direction work or shared study appears.

Include these details in the same response.

- **Implementation and compatibility** — Name the important files or components, what each does, the key decision you made and which existing behavior you preserved.
- **Verification** — Give the exact commands and outcomes, including failures, skips, unrun checks and reasons. Distinguish mocked tests, packaged behavior, installed behavior and live research.
- **Cost and time** — Separate measured values from estimates. Include model and provider costs in USD, elapsed seconds and relevant RAM or disk changes. Say what remains unknown.
- **Remaining work** — Identify limitations, assumptions, unresolved blockers and what the next prompt can safely rely on. Mention any unfinished part of this prompt explicitly. Do not claim a gain you did not verify.

### Phase-specific results to include

- **08A** — For 09A and 11A–11C, provide the ranking version, exact math fixtures, combined order, per-direction positions and recommendation flags.
