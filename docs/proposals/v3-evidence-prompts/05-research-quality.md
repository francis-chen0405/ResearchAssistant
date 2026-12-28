# Phase 05 · Review findings independently and release an honest brief

Work in the existing ResearchAssistant checkout. Implement and verify **only Phase 05** in this session. Build on Phases 01–04. Turn verified findings into a cited assessment of the exact claim. Keep partial and contrary evidence visible and distinguish a finished computation from a well-supported conclusion.

## How to work

Use **GPT-6 Luna High** subagents (`gpt-6-luna`, effort `high`) as much as possible. Give each helper a small, self-contained brief and exclusive file ownership. Parallelize independent work within available slots. Reuse helpers for follow-ups.

- Delegate work and study lineage, ranking and independent-source fixtures to one helper.
- Delegate reviewer and synthesis contracts, provider doubles and binding tests to a second helper after you define the trust boundary.
- Delegate API, history, results and export propagation to a third helper. Assign a single owner for each shared contract and regenerate dependent clients only when needed.

You own the criteria for sufficiency, model-call authorization, grounding and release semantics, final integration and user-facing wording. Verify findings against the relevant code and review every diff. If helpers are unavailable, continue directly and disclose it. Delegation applies only to this coding session. Keep the app’s model choices and budgets separate.

**Conserve usage.** Check `git status --short` first. Preserve existing edits and earlier phases. Use targeted symbol searches, short excerpts and the relevant handoff. Avoid broad scans, duplicate reads and duplicate tests. Open only the anchors needed for the current change. Use only the sections on validation, release and competitor designs in `docs/proposals/v3-evidence-quality.md` if context is missing. Backend paths below are relative to `backend/src/researchassistant/`. Before frontend edits, read `frontend/AGENTS.md` and only the applicable installed Next.js guidance. Use temporary fixtures and mock transports. Keep credentials, personal history and raw research data out of the repository.

## Failure to prevent

A completed run recommended one linked interview at 2.75/5. Its entailment and evidence quality were both 2/5. All three Director decisions reported insufficient evidence and the main gap was unresolved. A reader should be able to see that research ended, what it found, and how far those findings go. Preserve the useful evidence even when the claim cannot be established.

## Implementation

1. Trace the smallest relevant path through `storage/v3_projection.py`, `evidence/v3_ranking.py`, `storage/v3_transitions.py`, `storage/v3_progress.py`, `storage/v3_release.py` and `storage/v3_metrics.py`. Identify which facts come from the journal and which are presentation decisions. Use one authoritative result for live views, saved history, final API responses and exports.
2. Define a compact evidence assessment for the exact claim, scope, requested directions and required components. Separate run state, evidence status and review status. Cover strong, partial, conflicting and insufficient evidence. Explain decisions through findings and remaining gaps. Keep search intent separate from the actual support, challenge, qualification or unresolved relationship. A one-direction run must disclose the unsearched side. Absence of support is not contrary evidence.
3. Distinguish addressing a gap from closing it. A weak, conditional or tangential finding may narrow a gap. Require an explicit judgment with evidence IDs and sufficient coverage of the missing component before closure. Preserve conditions, uncertainty and counterexamples. For example, projected crop loss can clarify a mechanism without establishing human extinction. Use the same rules in Director opportunities, stopping and release.
4. Carry DOI, title, author and version signals into lineage checks. Handle same-study reporting, press articles, reprints, preprints and mirrored text across both directions. Keep provenance for every location. Count independent studies only where verified. Expose unknown lineage. Distinguish direct findings from secondhand reports and mark inaccessible originals.
5. Separate eligibility for recommendation from display rank. Define and version a transparent quality rule considering directness, entailment, methodology, credibility and source independence. Allow zero recommendations. A weak interview may appear with limitations even if it is the only source. Keep a strong but conditional result in context. Test a single decisive primary source as well as several dependent weak sources. Avoid a fixed minimum count that rewards padding.
6. Build a compact synthesis from the frozen evidence view. Bind each material statement to the exact finding IDs, locators, applicable direction and qualifiers. For unsupported components, state the gap. Then run an independent reviewer on the draft and the underlying bound passages, without treating analyst grades or the draft's confidence as truth. Check attribution, scope, measurement, causality, numbers, caveats, contrary evidence and independence. Keep source text untrusted. The reviewer may flag unsupported statements but cannot invent findings, modify original quotes or promote withheld evidence.
7. Use explicitly authorized, independently recorded review and synthesis calls within existing user-selected budgets. Prefer compatible configured model routes with distinct request identities. If new routes are necessary, version settings, prompts, packaged hashes and resume checks. Disclose use of a shared underlying model. Preserve the frozen comparison protocol for Phase 06. Neither a Director decision nor a deterministic text check counts as independent review.
8. Bound corrections to demonstrable errors. Revalidate the final text and its citations after any change. Reject or omit unsupported statements. If review is unavailable, fails, or lacks budget, return a clearly labeled limited result with verified evidence and no unreviewed confident conclusion. A zero-evidence run should explain what was tried without fabricating a release. Persist the exact reviewed version, status and reasons for replay. Historical V2 and V3 releases must remain truthful to their original checks.
9. Carry the distinction through `api/application_services/v3_live.py`, existing final results, history and exports. Keep the current source order authoritative, surface important qualifying findings, and make evidence status and review availability readable without opening diagnostics. Preserve generated contract imports and check the desktop consumer if API types change.

## Focused verification

Run the smallest relevant test selection once, by test name or node ID. Extend existing fixtures where possible. Rerun only affected failures after fixes. No full suite, live research runs or paid requests. Prefer targeted cases in `tests/test_v3_ranking.py`, `test_v3_release.py`, `test_v3_progress.py` and the narrow renderer hook test if touched.

- One weak interview plus an open gap produces no recommendation and no confident conclusion. A qualifying finding alone cannot close the central gap.
- Two copies of a paper count once. Independent conflicting results remain visible. A direct primary result can qualify for recommendation under the documented rule.
- A draft with an altered number, missing caveat or foreign citation fails review. A reviewer timeout or exhausted budget leaves useful evidence, an honest status and no duplicate dispatch on replay. Compare the settled API, export and history for the same fixture.

## Handoff

Report changed files, the exact checks and outcomes, remaining risks and any decisions the next phase relies on. Include the decision table for evidence and review status, one concise example of an insufficient result and the reviewer costs and identities Phase 06 needs to meter. Leave the changes uncommitted. Do not push, install the desktop app or start the next phase.
