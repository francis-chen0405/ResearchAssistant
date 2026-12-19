# 15 · Rank admitted sources separately by direction

Build the authoritative source ranking and recommendation projection used by both live and released results. Work in the existing ResearchAssistant checkout. Complete this increment and its tests, then stop. Leave changes uncommitted.

Read the **shared instructions and checks** in `docs/proposals/v3-implementation-prompts/README.md` and §§5–6, 11, 13, 15, 18 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Apply them to this prompt. Preserve earlier work. No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

**Prerequisites** — 13–14 supply assessed axes and admitted findings. Preserve provisional Source Selection history without giving it final ranking authority.

**Start here** — `agents/v2_source_selection.py`, `agents/v2_final_output.py`, `evidence/report_presentation.py`, `evidence/paper_identity.py`, `evidence/study_lineage.py`, `evidence/shared_data.py`, `evidence/source_display.py`, `contracts/model_evidence.py`, `api/application_services/evidence_projection.py`.

## Work

1. Use exact integer hundredths or Decimal for finding scores. In axis order, multiply entailment, evidence quality, relevance, directness and quotation usefulness by 40, 20, 25, 10 and 5, then divide by 100. Only admitted findings count. Separate assessed supporting and challenging relationships regardless of the search that found them. Exclude neutral and unresolved items from directional recommendations. Retain qualified evidence and warnings according to admission.
2. Within a source and direction, order by exact score, then higher entailment, higher quality, stable original location and finding ID. Take at most three, weighting 60, 25 and 15 divided by the weights present. Compare exact ratios by cross multiplication. Compute displayed source axes from the same top findings and weights. Store numerators and denominators. Display two decimals using half-up rounding only after sorting. Do not assign numeric scores to historical verbal labels.
3. Rank sources within each enabled direction by exact aggregate, then best finding score, best entailment, best quality and stable work ID. Mark up to five eligible works per direction. Proposed combined list sorts each work once by its strongest enabled directional aggregate with the same tie rules. Keep both rank/axis sets on mixed works. Put admitted context or opposite-only work without an enabled score after scored entries in stable order. Show actual relationship even when the search lane is disabled.
4. Keep all admitted findings nested, including fourth and later items. Suppress verified identical copies under existing strict rules. Flag shared or uncertain study relationships visibly. Never discount shared data, collapse similar titles, transfer provenance, or reward quantity, prestige or freshness. Recompute from durable facts on change and verify stored ranking identity on replay.

## Acceptance cases

- Axes (5,4,5,4,3) → 4.60. One 4.6 → 4.60. Scores 5 and 4 → 400/85 ≈ 4.705882. Scores 5,4,3,2 → 4.45. Confirm displayed axes reproduce the unrounded score before display rounding.
- Test equal displayed but unequal exact scores, ties at fifth, zero through six sources, one dual-ranked work, a strong challenge in a support-only run, a neutral finding and an all-fit skip.
- A shared trial receives no deduction. A verified mirror cannot multiply evidence. Out-of-order group completion and restart produce the same final order.

## Verification and handoff

Run the starting tests below and all new cases. Also run the Base and Full checks in the README, including relevant slow cases.

```sh
python -m pytest tests/test_study_lineage.py \
  tests/test_exact_body_mirrors.py \
  tests/test_result_display_projection.py \
  tests/test_v2_evidence_display.py \
  tests/test_v2_phase8_source_selection.py \
  tests/test_relationship_rendering_review.py
```

**Cost and elapsed time** — $0 extra model charges. Target under 0.1 s for an ordinary recomputation. Count scoring output in 13 only.

**Hand off** — Give prompts 16 and 20–22 the ranking version, exact math fixtures, combined order, per-direction positions and recommendation flags. Report actual checks, limits, failures and unmeasured items.
