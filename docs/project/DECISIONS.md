# Current decisions

This file records decisions that still govern current behavior. The exact preceding decision history is preserved in the [2026-09-26 archive](https://github.com/francis-chen0405/ResearchAssistant/blob/archive-2026-10-23-docs-baseline/docs/archive/2026-09-26-maintenance/DECISIONS.md); older complete records are indexed in [the archive guide](https://github.com/francis-chen0405/ResearchAssistant/blob/archive-2026-10-23-docs-baseline/docs/archive/INDEX.md). Completed plan files remain authoritative evidence for their implementation details.

## Research execution

- [Source recovery](../../.agent/plans/source-loss-recovery-2026-10-19.md) feeds early assessed
  findings into adaptive search, uses exact bounded extraction views and replacement candidates,
  and considers prior paper metadata as leads requiring fresh assessment. Per-source and run
  limits remain hard; unknown model usage is never refunded. Recommendations without evidence
  remain provisional, and retained counts do not establish evidence sufficiency.

- [Resume status projection](../verification/resume-status-2026-10-10.md) separates
  saved run status from this controller's worker ownership. Attempt failures remain
  in a bounded ephemeral cache; polling never writes or relabels the saved run.
  Restart drops attempt text but exposes unfinished progress as interrupted with
  no worker in this app. Active execution and committed terminal artifacts stay
  authoritative; exact resume compatibility and conservative reservations remain required.

- The approved [ALPR equity fixes](../../.agent/plans/alpr-equity-run-fixes-2026-10-02.md) require usable substantive content before fresh selection/extraction, preserving explicit legacy Probe-v1. Fresh assessment-v2 binds a terminal evidence/coverage status after analysis into the rendered release; incomplete/missing coverage or low evidence yield remains limited regardless of the earlier search stop. Historical assessment-v1 serialization and exports remain unchanged. No automatic additional paid research follows reassessment. Recognized OSF/RePEc archive identifiers produce conservative related-work notices with DOI/version safeguards; readable title fallbacks and contextual relevance labels are derived presentation and do not rewrite snapshots, source families or admitted statements.

- The approved [private-surveillance repair](../../.agent/plans/private-surveillance-run-fixes-2026-10-02.md) separates new-policy evidence relationship from search provenance. Support-directed search may encounter challenging evidence and vice versa; disabled search lanes remain disabled. Valid unrelated assessments are relevance rejections. Legacy policy meanings, immutable artifacts and existing quote/quality/budget gates are preserved. Post-analysis evidence sufficiency is assessed separately from the earlier search-yield decision.

- Fresh website, API, and ordinary CLI requests select the v2 pipeline. The bundled native provider executor is retired. The explicit `legacy_runner` boundary accepts externally supplied runners and remains for embedding and lifecycle tests. The controller retains `runner` as an alias and rejects supplying both before allocating workers; CLI identity injection remains explicit.
- Fresh v2 stages import neutral source-evidence and Analyst helpers. Historical agent imports remain supported; native execution and both orchestrator aliases are retired. `researchassistant.evidence.evidence_core` owns snapshots/quotations and `evidence_analysis` owns Analyst/admission helpers; historical agent facades resolve to those same implementations.
- Fresh execution uses one run-owned typed stage policy: Scout 4–6 (25-second
  expansion), Capture 4–6 (5 seconds), Extraction 4–6 (7 seconds), Analysis 5–8
  (13 seconds). Expand only under sustained full utilization with two waiting
  tasks, available provider/budget capacity and downstream waiting below 8/8/10.
  Shrink after 30 seconds of lower demand without cancelling work. Independent
  Extraction/Analysis queues retain a single whole-source allowance until durable
  terminal settlement, preserving rolling refill, early half-allowance and saved
  dispatch order. One model capacity owner limits all physical requests to ten,
  prioritizes pending Planner/Gap decisions, and rotates other stages. Explicit
  overload halves provider capacity with at least 30-second cooldown and gradual
  recovery; no retry is added. Admission precedes fresh attempt journals; transient
  intent callbacks never enter persistent request identity. Capture has a separate
  shared six-transport bound and retains one browser. New Scout plans use six-source
  batches; saved 8/15/20-source plans keep their exact boundaries. See the
  [implementation/review handoff](../../.agent/plans/fix-5-adaptive-concurrency.md).
- Each of seven active model stages has an explicit selectable route. A selected choice, route settings, price cap, stage allowance, and run configuration participate in frozen identity. Defaults and the historical Standard profile remain distinct. See [per-step model choices](../../.agent/plans/per-step-model-choices.md) and [model settings](../model-settings.md).
- Physical provider attempts reserve their calls, tokens, and conservative cost before transport. Unknown or missing usage does not erase exposure. Historical costs and run identities are not rewritten.

## ALPR review fixes — 2026-10-01

The user-approved [A–G fixes](../../.agent/plans/alpr-run-fixes-2026-10-01.md) preserve immutable historical artifacts. Result presentation is derived read-only: admitted statements retain Ledger-bound citations, research direction and evidence relationship have separate labels, final source dispositions are distinct from selection history, and current stopping/coverage disclosures may supplement historical rendered text without regenerating it. Future physical completions may retain optional input/output/cache splits; unknown historical splits remain unknown. Study-lineage warnings disclose shared DOI metadata or possible title matches; they do not merge source-family IDs, count independence, change scoring, or infer verified identity from titles alone.

## Evidence, storage, and application boundaries

- Connection and pool failures that precede HTTP dispatch are recorded separately
  from unknown outcomes. Their reservations remain consumed, while independent
  searches retain their existing eligibility and limits. Read/write interruptions
  remain unknown and block further dispatch; final stopping disclosures explain
  that interruption instead of implying sufficient research coverage.
- Fresh selection may correct a Cambridge review attachment's citation to its
  parent article only when the captured first-page title and DOI confirm that
  identity. Unverified reviewer authors and dates are omitted. Original discovery
  metadata, snapshots and historical reports remain unchanged.

- Approved R37–R52 repairs preserve query-lane provenance independently from
  evidence relationship, version fresh quotation context/offset handling and
  admission wording, and make dependent stage/admission commits atomic. Old
  ranking-only recovery explicitly discloses lost Scout decisions and uses the
  existing ranking fallback without a replacement call; physical charges and
  unknown reservations remain immutable. Optional unrepresentable author metadata
  is omitted from bounded identity projection without truncating or rewriting the
  original observation. Native evidence integrity failures remain per-record
  read-only diagnostics. Historical rendering, policies and exact resume gates
  remain authoritative; no research budget or prompt is changed.


- [Prompt 12 ownership](../verification/contract-ownership-2026-10-10.md) places stable
  search/neighborhood, retrieval, extraction and historical result shapes in neutral
  contracts, retaining old public objects through re-exports. Pure query validation
  and metadata identity do not load research execution. Historical inspection is a
  validated storage reader; external runner injection remains explicit through `legacy_runner`; the native executor is retired.
  All six restricted import exceptions have migrated, so contract/storage rules now
  also reject research imports. Storage's provider URL and saved-response parsing
  helpers remain allowed and documented. No prompt, released text, policy or stored
  fingerprint is converted; source changes require new runs under the exact gate.

- Read-only provider inspection can reconstruct the two recognized historical
  Planner families whose web queries retained academic-study intent. Decoding
  requires the recorded schema, prompt, policy and valid provider fingerprint;
  all original query values and run relationships remain checked. Ordinary Planner
  reads and resume remain strict, and historical Planner objects cannot be admitted
  through Planner/query persistence. Report exports supplement full verified
  database backups; unreleased research still needs its historical readers.

- [Desktop shutdown](../verification/desktop-shutdown-2026-10-10.md) starts with
  pipe EOF and preserves Python's 90-second drain under a single 150-second outer
  deadline. The 30-second whole-startup timeout uses the same teardown path.
  POSIX launchers stay in the backend group until a fresh PID/request acknowledgement
  permits detachment. Failed handoffs terminate the launcher without running acquisition.
  POSIX owns dedicated groups; Windows uses the backend handle and an enclosing
  kill-on-close Job before bootstrap. Teardown excludes native modal dialogs and
  never writes completion, deletes SQLite sidecars or refunds unknown reservations.

- Research admission and idle-only service/credential/import changes share one lifecycle
  coordinator. A short mutex orders reservations and the in-memory worker ownership check;
  slow work runs outside it. An admitted/pending worker blocks ordinary stop with 409,
  including during cancellation/draining. A change in progress blocks new admission until
  completion or failure; callers retry explicitly. Concurrent database workers, native-vault
  rules, exact process ownership and conservative audit reservations remain intact. See
  [the lifecycle verification](../verification/service-lifecycle-2026-10-10.md).

The user-approved [discrimination-run fixes](../../.agent/plans/discrimination-run-fixes-2026-10-01.md) exclude unrelated findings from new claim admission under versioned policy. Ordinary attributed/scoped statements pass the existing qualification gate; a qualification repair stays within the bounded Analyst allowance. Extraction retains the complete source once in the rendered input and uses the original snapshot for exact quotations. Oversized sources remain subject to existing caps; source cap blocks may be skipped while run-wide exhaustion still stops work. No passage truncation or increased allowance is introduced. Optional cache-write telemetry distinguishes reported counts from conservative pricing assumptions; historical unknown values remain unknown. UI source counts and stopping disclosures are derived read-only, and conservative mirror warnings never merge immutable source families or imply independent replication.

- Exact quotations, source provenance, separate Evidence Quality and Claim Fit scores, immutable Ledger/output artifacts, and deterministic final validation remain required. Analyzer Admission checks structure and policy; it is not independent proof of entailment.
- The completed [database integrity verification](../verification/database-integrity-fixes.md) added schema 14 for nullable cache-token accounting fields. The [database review](../../.agent/plans/database-review-2026-10-03.md) advances writable databases through schema 18: migration 15 preserves cache-write tokens/cost basis, and migration 16 protects same-run ownership and referenced keys. Migration 17 adds measured history/evidence indexes. The approved October 15 fixes add migration 18 for v2 round-four admissions, preserving historical declarations, rows, triggers and indexes. Migration 19 adds V3 tables. Read-only inspection supports schemas 7–19. Shared preflight rejects damaged schemas without repair; recognized writable upgrades retain verified recovery copies. History and status inspection use validated read-only access. Public reads own one validated snapshot; polling does not overlap requests. Retain full request-time validation and rollback journaling by default: the measured WAL speedup does not establish a safe checkpoint/sidecar lifecycle. Both modes have coherent-reader coverage. The default one-second SQLite wait produces retryable contention diagnostics without replaying provider calls or reservations. V2 research writes use a five-second SQLite wait while the run owns the database lock, from initialization and Planner startup through terminal publication. This covers progress-reader overlap before any provider dispatch; idle inspection keeps its one-second bound. Contention never replays an operation or provider request. See [SQLite status polling](../../.agent/plans/sqlite-status-polling.md).
- Desktop credentials remain in native macOS Keychain or Windows Credential Manager. Secrets are not placed in browser storage, logs, SQLite, exports, or child arguments. OpenAlex and optional PubMed API keys are sent to their respective upstream services in HTTPS query strings. Runtime data remains outside the application bundle and checkout.
- Package metadata uses the Python distribution name `researchassistant`, version `0.1.0`; user-facing CLI and application copy use `ResearchAssistant`. Streamlit remains outside the base install and is installed only through `backend/requirements-legacy.txt`. The `dev` dependency set includes `httpx2` for Starlette tests; versions are constrained in `desktop/constraints.txt`.
- Backend implementation modules use canonical `researchassistant.*` imports grouped by contracts, research, evidence, storage, platform support, runtime, and common helpers. Installed `models.py` and `store.py` facades in `backend/src/` preserve legacy imports; `backend/src/cli.py` preserves the script launcher after installation. The identity surface must cover the organized package sources and bundled PDF font bytes. If a source or executable change alters the exact run identity, new research must use a new run; saved history is never rewritten and remains available for inspection/export.

- Frozen builds preserve an interpreter-provided TLS certificate-rejection policy
  unchanged when present. Its bytes participate in executable identity. A fresh
  frozen TLS/client preflight runs with no developer tools on PATH before backend
  staging succeeds; hostname and certificate verification remain required. The
  same isolated diagnostic can check strict Wigolo identity on an HTTP loopback URL
  without starting application state or accessing credentials.

- Non-editable wheel builds recreate their managed build output before copying
  current modules, preventing deleted execution code from returning through an old
  setuptools cache. Cleanup is restricted to the project's build directory;
  source paths and editable installs are preserved.

## Source dispositions — Prompt 15

The [approved October 15 repairs](../verification/full-review-fixes-2026-10-15.md)
bind public result reads to the saved run/claim and original release hash. Fresh
metadata ranking v4 retains normalized cues and IPv6 identity while explicit v2/v3
dispatch preserves old scores and identities. Acquisition provenance v5 and PDF policy v2 identify protected public
connections/browser requests and an owned PDF worker. These source changes require
fresh research; saved artifacts, research judgment policies and unknown reservations
are not relabeled. The already installed/locked httpcore 1.0.9, ipaddr.js 1.9.1 and
Playwright 1.60.0 dependencies are now explicit for these integration boundaries.

`source-leads-view-v1` is a derived read-only projection of persisted same-run
metadata, Scout/ranking, capture/Probe, selection, analysis and admission records.
Missing stages remain unknown; search direction never determines evidence
relationship. This does not change query compiler v3, discovery policy v3, Probe v4,
budgets, prompts or admission. The independently testable improvement is access
to saved sources/reasons without a final brief. Useful recall and human readability
remain unmeasured; query relaxation remains a measured proposal pending genuine
responses and labels. New backend source identity requires fresh runs; historical
records and the frozen Prompt 14 authorization are never relabeled.

## Source discovery foundations

Each fresh search round gives the first planned text query for every configured
provider one logical page before optional deeper pages or additional text queries.
The first pass holds one retention slot for each pending eligible provider. If
fewer slots remain, providers use them in query order. An empty page or known
failure leaves its slot available. All physical steps use the existing request
and cost limits. A genuine unknown outcome stops further transport and keeps its
reservation. The scheduler leaves yielded queries open with their validated page
checkpoints and cursors, then rechecks available budgets before continuing.
OpenAlex and arXiv continue from the saved page length. A clipped fixed SERP page
ends that query to avoid skipping its omitted ranks. OpenAlex citation expansion
keeps its separately authorized one-hop execution and shares the provider limits.

Fresh acquisition uses [Probe v4](../verification/acquisition-usable-fallback-2026-10-09.md)
to continue after unusable captures within existing URL/method/time budgets. Usability
is independent of claim relevance and evidence direction. Per-attempt response/snapshot
records commit before further work; completed captures replay without transport, while
unknown outcomes require a new run. Historical Probe v1–v3 behavior remains unchanged.

Fresh seed expansion uses v3 after the [limit investigation](../verification/citation-expansion-limits-2026-10-09.md):
completed graph responses consume shared retention, and exact replay retains its original
physical parse limit while acceptance respects current capacity. Prior seed-policy dispatch,
immutable attempts/provenance, conservative reservations and the 3/10/30 and shared OpenAlex
10-request/$0.01 ceilings remain. Existing bindings cannot be relabeled; changed source
requires a fresh run under the compatibility gate.

All six phases of the [source-discovery plan](../../.agent/plans/source-discovery-v2-2026-10-05.md) are implemented in current source. Phase 1 introduced an opt-in policy and immutable typed handoffs while retaining the prior production policy; Phase 6 subsequently activated product policy v3 for ordinary fresh runs. The phase notes below record how the current rules were established. [STATUS](STATUS.md) owns delivery and acceptance state. Metadata depth is independent of `sources_per_stance_per_round`. Fair allocation uses stable enabled lanes and protects downstream model capacity. Native capability declarations do not authorize unsupported adapter transport or overstate effective depth. The three-request logical bound includes retries and metadata subrequests; PubMed therefore has at most one complete two-request metadata page under that bound. Existing provider ceilings remain unchanged.

New checkpoints and physical reservations reuse `v2_artifacts`; historical fingerprints, contracts and source meanings retain their original interpretation. Incompatible new settings require a new run. Unknown outcomes keep conservative exposure and stop further requests; any future recovery semantics require a separately versioned policy. Discovery items, edges, scores and previews cannot authorize factual evidence admission. Current acquisition, extraction, Analyst and deterministic admission remain the evidence boundary.

Phase 3 extends fresh discovery with durable bounded pagination (default depth 20, maximum requested depth 50, no more than three physical attempts per operation), deterministic ranking from common metadata signals, fair Scout allocation and ranked acquisition shortlisting. Effective depth always respects executable provider capabilities and tighter request/cost budgets. Raw retention is capped at 300 per round and 1,000 per run; Scout is capped at 60 per round, in newly frozen batches of at most six (recorded historical sizes are retained) and at most two attempts per batch; acquisition is capped at 25 per round. Search direction is provenance only; rank never interprets support/challenge, missing fields remain neutral, and conflicting metadata is recorded rather than silently resolved. Identity grouping uses conservative work anchors and does not assert study independence. Every enabled direction/provider lane receives a first pass before repeated strategies consume retention headroom. Completed pages and independent parser receipts checkpoint durably; cancellation/resume does not replay completed or terminal pages, and substituted page candidates fail provenance checks. Exa uses an effective result cap of 25 with $0.02 default-depth and $0.03 policy-depth request reservations, while retaining the established $0.18 total /18-request ceiling. Phase 4 activates deterministic exact snapshot previews in fresh Probe v3/selection-v2, with bounded windows and separate acquisition-usability/relevance diagnostics. Historical Probe v1/v2 and selection-v1 preserve serialization, prompt bytes and policy meaning. Full rendered selection input including adapter overhead is capped at 24,000 tokens through an audited whole-source shortlist; omissions remain in the complete pool/queue, downstream source capacity is protected, and lower configured ceilings remain authoritative. All ranks, Scout dispositions, shortlists and previews remain discovery/selection metadata and cannot satisfy the acquisition, snapshot, exact-extraction, Analyst or admission gates.

Phase 5 activates OpenAlex exact scholarly identity lookup and provider-reported one-hop
references/citing/related discovery inside existing Round 2–4 lane slots and Governor
permission. Three owned relevant seeds, ten unique neighbors per seed and thirty per run
are maximums; remaining shared budgets dominate. Each HTTP request reserves from the existing
10-request/$0.01 OpenAlex envelope. No title-only identity, hidden retry or new graph quota.
Author observations may be compatible subsets when exact identifiers, title and year agree;
conflicting author sets and bibliographic identifiers remain unresolved. Identity aliases
are checked before seed caps and persisted edges, including IDs learned by exact resolution.
Fresh capability/seed/prompt/schema identities require a fresh run. Exact bounded response
bytes commit with completion; pure re-parsing validates checkpoints and raw candidates on
resume, and unknown outcomes cannot repeat. Graph action provenance replaces query text
without inventing a query or evidence snapshot. All candidates retain the ordinary snapshot,
quotation, Analyst and deterministic admission gates. Historical optional fields serialize
as before, and released history remains unchanged.

Phase 6 activates fresh product policy v3 for ordinary API/desktop/CLI requests, with
metadata depth 50, paper expansion enabled and lexical scholarly search by default.
User depth choices 10/20/50 are independent of the per-direction acquisition target
(5/10/20/30, default 20). Current product runs allow up to 60 acquired clusters per round
(30 for each enabled direction) and 240 survivors across four rounds; provider and
run budgets still dominate. Historical discovery policy caps remain unchanged. Automatic selects lexical
deterministically. Semantic requires selected OpenAlex and never enables an unselected
provider. Disabled expansion is enforced at offering, execution and durable policy validation.
Direct-v2 omission and the explicit legacy runner preserve their prior dispatch; missing
historical fields serialize as before. Changed controls require a fresh run. Optional counts
and trails are read-only presentation, and released text/hashes remain immutable. Synthetic
evaluations report acquisition failures and independence abstentions separately from discovery
recall; model selection/admission and live research quality are not measured by that runner.
Displayed seed-derived candidates count accepted expansion edges rather than rejected raw hits.
The evaluation requires exact fixture provider identities and keeps same-title works and
their acquisition URLs separate; missing or unknown IDs fail explicitly without title fallback.

## Release boundary

macOS remains the first release target and Windows public release is deferred. The five-submission paid acceptance allowance is exhausted; further live research requires new explicit authorization. The unsigned Mac candidate has not cleared live-quality acceptance, clean-machine installation, minimum-OS, signing, or notarization gates. [Prompt 17](../verification/windows-ci-durability-2026-10-13.md) records actual current-source Windows Server 2025/NTFS CI/native evidence and exact remaining limits; it does not authorize publication or substitute process termination for physical power-loss evidence. See [desktop operations](../../desktop/README.md) and the current [status](STATUS.md).

The preceding authorized release work is [current Mac build and release-gate verification](../../.agent/plans/mac-current-build-release-verification-2026-09-28.md). It does not renew the paid-test allowance or change research policy, persisted historical data, or the release boundary.

The preceding testing fix is [adaptive budget route failure](../verification/reviewer-route-testing-fix-2026-10-01.md). It preserves deterministic final review, historical routing, and conservative budget protection.

The completed [comprehensive code audit](../../.agent/plans/comprehensive-code-audit-2026-10-01.md)
preserves those boundaries and adds verified integrity, accounting, lifecycle, and
UI repairs. Physical prompt reservations include adapter-added instructions;
presented actual usage comes from independently complete physical-call audits;
desktop exports use same-origin API requests. The [report](../audits/2026-10-01/README.md)
records verified local artifacts and coverage limits. Installation, live quality,
and signed-release acceptance remain separate from offline audit completion.

## Backend and renderer ownership — Prompt 08

The Python distribution lives in `backend/`, with one canonical implementation under
`backend/src/researchassistant/`. API/services use `researchassistant.api`, providers use
`researchassistant.providers`, agents use `researchassistant.agents`, and shared renderer/
synthesizer code remains in `researchassistant.evidence`. Historical namespaces under
`backend/src/` alias canonical module objects. The Next.js renderer owns root `frontend/`.

`tests/pyproject.toml` owns workspace checks; backend metadata and the self-contained
source-distribution build hook own installation. `scripts/build_distribution.py` remains
a workspace facade. Installed/frozen source identity binds the new logical backend
paths, exact configuration bytes, all source/prompt/font bytes, and frozen executable
bytes where applicable. No stored fingerprint is converted and resume gates are unchanged.
The CLI facade is `backend/src/cli.py` and the Mac command file is under `desktop/`; the historical
`.agents/PLANS/` record retains its path. Native app replacement and publication are
separate delivery actions.

## Approved full-review admission/capacity/CLI repairs — R34–R36

Keep admission and its checkpoint atomic without a schema change; preserve and
validate original relational-only prefixes rather than reconstructing their dates.
Use explicit selection/shortlist v3 for the four-round 100-source bound; enforce the
older 75-source limit on prior policies and keep all research/input budgets intact.
CLI configuration errors report owned safe field labels instead of Pydantic input
or context. Historical artifacts, prompt/scoring policies and resume gates remain
unchanged. Exact verification and the incomplete manual review are in the current
review record and STATUS.

## Approved R53–R55 recovery and presentation decisions

Persist bounded-stage intent before provider dispatch and save typed outcomes before
aggregate completion. Reuse known outcomes under the exact saved request identity;
never infer an unsaved model decision from a completed cost audit or repeat an
unknown call. Keep original selection quotas/budget inputs, attempt counts and
reservations, while admitting future physical calls against current durable global
accounting. New checkpoints use the existing immutable artifact boundary.

Use explicit relationship-aware synthesis v2 and evidence validator v4 for new
Analyzer output. Search direction remains provenance. Preserve historical template
text, released hashes and omitted optional fields; retain existing qualification
warnings and prohibit Analyzer relationship labels on historical Reviewer records.
The full-review report owns remaining findings, and STATUS owns actual validation.

Approved R56–R59 retain exact Source Selection input/budget/shortlist and the initial
Planner request/outcome, reuse completed work and stop on unknown outcomes. Preserve
original plan dates and recover consistent partial plan publications. Selection
queue accounting subtracts its recorded attempts once from its original balance;
new calls remain subject to current durable limits. The checkout launcher uses a
45-second monotonic readiness deadline independent of Electron. Maintain current
guides against live schema/security/identity owners; archived records remain exact.

## Folders-only root — October 18

The user requested only folders and README at the repository root. Keep the ten
existing folder owners and README; instructions live in `.agent/AGENTS.md`, linked
from README. Workspace checks use `tests/pyproject.toml`: run `python -m pytest tests`
and pass `--config tests/pyproject.toml` to Ruff from the repository root. CI uses
those same explicit paths; coverage passes `--cov-config=tests/pyproject.toml`.

Each owner has its own ignore and LF rules, so a fresh clone retains generated-file
and nested private-input exclusions without a root Git configuration file. Existing
checkout-only root data remains protected by local Git exclusions and is untouched.
The Mac checkout launcher resolves its parent from `desktop/`; the duplicate root
CLI wrapper is removed in favor of the byte-identical installed/backend facade.
Backend metadata, runtime resources, source identity and the installed app are unchanged.

## Approved selection coverage, article identity and reporting — October 21

Keep full source provenance locally while sending a versioned compact source view
through both ordinary and native model renderers. Bound preview bytes with exact
snapshot offsets and disclose omissions. Preserve the 24,000-token input ceiling,
existing reservations and recommendation/analysis distinction; do not fill a quota.
Expose considered/omitted counts so a small recommendation list cannot imply full
comparative coverage.

Collapse confirmed retained mirrors before early/final assessment using consistent
DOI anchors plus matching full normalized titles. Preserve search directions and the
earliest round's canonical identity, every immutable snapshot and all original URLs.
Never relabel quotations from another snapshot or count mirror locations as independent
studies. Uncertain identities remain separate. New policy/code identities require a
fresh run rather than changing saved evidence judgments.

Derive blocked/unknown query counts from durable receipts and physical starts; keep
saved stop text/artifacts untouched and add truthful live diagnostics. Unknown request
outcomes retain their conservative accounting and stop further provider dispatch.
Offline replay verifies coverage and accounting mechanics, not research-quality gain.

## Claim-aware source prioritization

Fresh discovery binds ranking v5 and Scout v3. Rank plausible evidence using claim
facets, primary-data and comparison cues, and actual material gaps. Search direction
records provenance. Scout uses the exact claim and keeps useful uncertainty eligible
for capture. Give one credible counterevidence lead and one strong gap lead early
priority within the existing acquisition limit. The rank and Scout decisions remain
metadata triage. Admission still requires the normal snapshot and quotation checks.

Use exact location or consistent publication identifiers for mirrors. Preserve the
earliest adequate capture. Before final analysis, a previously truncated capture can
yield to a verified alternate with complete, longer text. Analyze the alternate under
its own snapshot and retain the earlier assessment and both locations. Keep distinct
publications and disclose common data when captured text
explicitly identifies the same registered trial, cohort, or dataset as an input.
Other overlaps remain unresolved. Historical prompt bytes, policy identities and
the exact resume gate retain their existing behavior.

Fresh analysis also skips whitespace-equivalent captured bodies in the same search
direction. Incomplete captures require at least 1,000 captured words and the same
substantial dated first-page cover and explicit revision labels. Common navigation
alone is insufficient. Preserve symbols, numeric notation and changed text exactly;
near-identical reports with extra text receive only an unconfirmed display notice.
No quotation, Ledger statement or source family is reassigned to another snapshot.
Already assessed ownership wins, and mirror decisions retain checkpointed replay.

Extraction and Analyst context use deterministic claim-focused sentence windows
alongside existing result, caveat and Probe cues, within the existing 8,000-byte
extraction and six-excerpt context bounds. Sentence IDs and quotation offsets stay
bound to the immutable full snapshot. The guidance distinguishes permitted playing
time, recommended capacity and completed use from replacement lifespan. This adds
no model calls and does not establish the truth of a finding or guarantee its selection.


## Mild pending-source scheduling preference

`pending-gap-preference-v1` adjusts the existing final-analysis pending baseline,
including post-analysis follow-up, after assessed sources and exact-body mirrors are
removed. Freeze one immutable decision and its complete queue/latest-assessment input
hash before dispatch. No new gap assessment occurs between these analysis waves;
consume the saved order without applying repeated boosts. Prefix removal cannot
increase displacement. Started work without a saved decision retains baseline order.
Historical artifacts and exact source-identity resume gates retain their meaning.

At most two absolute positions of movement are allowed in either direction. Preserve
direction/recommendation slots, family occurrence layers and each family's member
order, with stable ties within those partitions. Every inverted pair must retain the
existing source-type priority and use completed, usable preview-v2 scores on the same
0–100 scale, with at most five points of relevance deficit. Missing type or incompatible
preview scores prevent movement. These are conservative product bounds, not measured
optimal settings.

Only current material gaps with an explicit matching missing/partial/conflicting
coverage component qualify. Match an adjacent pair of distinct case-folded words,
each at least four letters and outside a fixed generic-word list, in the gap's missing
evidence and an exact preview passage outside title/bibliography. Exclude pairs already
in the claim. No stemming, paraphrase inference, query provenance, selection rationale,
stance inference, redundancy penalty, coverage closure or extra model calls are used.

## Live source shortlist

Read one bounded database snapshot from the desktop inspection API. The durable
Scout plan and completed batch outcomes can supply cards before a Scout aggregate
exists. Use saved capture and Probe results for access labels and ledger rows for
admission. Rank and screening notes remain labeled discovery material. Exact
passages stay in the evidence views. Across rounds, a saved DOI rank key can
link cards when the complete components agree on the DOI and a substantive
normalized title. Explicit clusters, mirror links and verified paper audits
retain their recorded ownership.

Give up to four slots to the strongest matches, two to distinct recorded study
designs or assessed relationships, and one to a promising later-round work. Keep
other finds in All sources and the research trail. The renderer holds the visible
cards while a reader hovers, focuses a card or opens its details. Saved results
continue to load during that interaction.

## Result page evidence picture — November 13

The result Summary shows one conservative label computed by the renderer from the
admitted evidence display projection. It is display only: the saved brief, release
hash, validator and exports are unchanged. Approved by the user on 2026-11-13.

- Count each publication once. Records are one publication when they share a data
  family, a verified DOI or canonical URL, a recorded study-lineage notice, or the
  same normalized title. A title-only grouping is disclosed as unconfirmed. Grouping
  only lowers counts.
- A Direct finding has claim fit 4 or higher (3 is Partial, 2 Background).
- "No usable evidence found" when there are no findings.
- "Evidence mostly supports" (or "mostly challenges") only when that side has at
  least two Direct publications, at least twice as many Direct publications as the
  other side, and at least two thirds of all counted publications.
- "Evidence is mixed" when both sides have a Direct publication and neither passes
  that test; otherwise "Evidence is limited or indirect".
- When one direction was not researched, the result header says which direction
  was searched (for example "Supporting evidence only").
- The label never states that a claim is true, false, proven or established. The
  existing policy still holds: finding counts alone do not establish balance.
- On 2026-11-20 the user removed the Summary's "How to read this" notes (model-only
  review, unresearched direction, incomplete coverage, counts not deciding
  balance). The Summary's coverage sentence and the header's direction chip remain.
  The counts note moved to the top of the Method tab; the model-only review note was
  dropped.

Source labels (publisher name, type, study design, year, lead author, publisher
interest) have one owner, `evidence/report_presentation.py`, exposed as optional
display fields on `V2SourceTitleDisplay`: a generic host rule plus one small
publisher table. Missing values stay missing in the result page; export wording
keeps its explicit "not recorded" phrases.


## Evidence-grounded follow-up strategy

Use deterministic saved observations rather than another classification call. Gap
association requires explicit query targets, Analyst addressed-gap IDs, or an exact
saved source UUID referenced by the current gap assessment. A discovery-target link
remains a lead. Otherwise retain unassigned counts and a bounded source-level sample.
Opposite relationships or search directions do not establish contradiction; require an
explicit conflicting coverage record tied to the exact dimension and claim component.
Historical access failures remain visible after recovery without diagnosing an active
access problem. Provider errors, skipped work and missing parse outcomes cannot imply
research absence. Freeze one shared planning input before dispatch and replay it on
resume. Existing novelty, recovery, continuation, pending-capture and budget gates
remain the work authorization boundary; this context cannot admit evidence or close gaps.

## Staged V3 run identity and round consumers

The internal run owner selects the exact `researchassistant-v3` family only with
an explicitly supplied settings snapshot. Historical strings ending in v3 still
belong to their recorded families. Bind the original claim and executable bytes
alongside resolved settings. Expansion actions inherit the parent's search round.
The six rounds share 240 survivors, 1,000 raw results and the configured model
ceilings. Each selection input still fits 24,000 tokens including overhead.

Keep the following V2-only consumers on their original validators until the
corresponding V3 reader and writer are connected together.

| Phase | Consumers of bounded rounds and identities |
| --- | --- |
| 05–06 | Capture journals and acquisition ranking, discovery_v2, metadata_ranking, paper_identity, query_retrieval, v2_discovery, v2_acquisition, query_execution and page replay |
| 07–08 | model_contracts query rounds, research_selection, model_evidence, v2_source_selection, v2_evidence_analyst, admission and ranking projections |
| 09 | research_planning, research_gaps, research_coverage, research_round_four, adaptive handoffs/summaries, post_analysis_round, round_four_* authorization and reconciliation, discovery_store and v2_orchestrator diagnostics and replay |
| 10 | neighborhood, seed_expansion, expansion origins and provider receipts |
| 11 | source_leads keys and filters, live_contracts, live_progress, discovery_diagnostics, live_history, evidence_projection, result_reads, v2_final_output, release/export validators and generated renderer types for progress, leads and results |
| 12 | Integrated startup and resume dispatch after the consumers above are ready |


Schema 19 keeps the V2 run/source uniqueness rule. Only an intentional writable
open can upgrade. The V3 manifest and identity are created together after the
family check. `storage.v3_transactions.append` owns the transaction, including
the journal revision and immutable finding, quotation, completion and release
projections. The original revision survives exact replay. A receipt with
`inserted=False` never grants another dispatch. A new intent still needs the
run owner's capacity and spending authorization. An intent without a known
outcome blocks automatic restart until reconciled.

`read_checkpoint` reconstructs one run inside one validated read-only snapshot.
Every group uses finding IDs bound to the saved selection and source, so the
second group can settle independently. Completion requires an explicit outcome
for every group, including withheld items. An empty extraction has no groups.
The order record binds the prior live revision and release hash. Final content
generation and verification belong to phase 11.

## Progressive spending for internal V3 runs

Use `research.v2_orchestrator._v3_budget_scope` for budgeted work under the run
lock. Its `RunBudget` owns the one scheduler. A dispatch uses a raw adapter,
without a V2 budget wrapper or a second route reservation. The policy identity
is `researchassistant-v3-progressive-v1`. V2 still follows its original Governor,
selection, early assessment and round-specific checks.

- Build the complete templates with `model_work`. Identify a source before its
  first hold and retain that UUID through assignment. Analyst index 0 or 1
  identifies its position in the immutable extraction partition. Other steps
  use stable action IDs. Give each physical service subrequest its own index,
  adapter fee bound and digest. A zero fee needs an explicit free basis.
- Use `protect_v3_followup` with pending Director, Search and selection steps.
  Pass `None` for decisions already completed or selection skipped by all-fit.
  Include every request needed for a provider page, a Scout batch per query,
  capture and one source pair. Supply extra expected batches for forecast
  sizing only. Use `protect_v3_source_queue` on the ordered outstanding pairs.
  It tries all-fit first, then charges for selection and protects a viable prefix.
- `choose` tests competing plans in downstream priority order. A hold protects
  its concrete bounds. Only `dispatch_model` and `dispatch_service` acquire a
  physical slot and convert work to a durable start. Recheck after settlement,
  using the scheduler notification when a pending charge can make work fit.
  A saved decision, repeated receipt or forecast never grants transport.
- The journal binds a source start to its exact attempt and commits the outcome,
  projections and accounting together. A missing outcome blocks automatic
  resume. Reconcile a known response by its physical ID without resending.
  Unknown usage keeps the whole commitment. Release only remaining planning
  holds against the recorded reason and receipt. Cancellation closes unused
  slots, leaving physical charges intact.
- Use `read_checkpoint(...).budget.progress()` for numeric balances, forecast
  errors, missing measurements and unusable results. The complete checkpoint
  also contains private results. Each stage uses the latest 50 compatible
  measured calls including this run once. Below ten observations the default
  is the full selected bound. Otherwise reprice observed outputs at the new
  uncached input with write fees and use nearest-rank p90. Physical admission
  always uses the maximum. Historical V2 calls lack comparable identities.

## Mapped capture for internal V3 runs

Keep the legacy text-only normalization, response caps and snapshots for V2.
Use `CaptureConfig` for V3. Bind the service request to
`fingerprint(adapter.capture_input(request, run.raw_claim))`. After the
action and hold, call `agents.v3_capture.capture_source` with the same work
key, provider and request. The scheduler owns transport and browser leases.
Each known alternate uses a separate authorized attempt. Read the completed
`BudgetFinish.capture.snapshot` from the checkpoint. Missing outcomes remain
unresolved. A failed parse or a page without readable text is an access limit.

- `researchassistant-v3-select-v1` binds the exact claim digest and uses its
  first 512 characters for inexpensive clues. The owned worker inspects up to
  512 outline nodes and two opening pages already charged to the page budget.
  With no useful structure it samples the first and last pages and evenly
  spaced interior positions, rounding ties down. One slot takes the first page.
  `extracted_pages` counts every pypdf extraction including missing or failed
  text. `prescan_pages` is a subset. `table_pages` records separate layout work
  on at most 12 retained candidates. Limits include 50,000 page references,
  150 extraction calls, 100,000 whitespace-delimited source words, 4 MiB of
  normalized text and 16 MiB of worker output. Tighter settings still bind.
- `MappedSnapshot` preserves the normalized text SHA-256. Its ID additionally
  binds the run, attempt, resolved URL and map fingerprint, including the
  input bytes' digest, parser identity, selection policy and structural data.
  `mapping.blocks` uses one-based PDF pages or null for web text. Coordinates
  are zero-based Unicode character offsets with an exclusive end. Two newlines
  separate blocks. Never quote across that join. `mapping.omissions` uses
  inclusive physical page ranges. An optional start and end identify the lost
  suffix in normalized page-local coordinates. `losses` records conversion,
  parsing and other limits. Missing fields and unobserved sections are unknown.
- For phase 06 use `contracts.v3_actions.mapped_passages(snapshot)` for ordered
  sentence IDs and `snapshot.verify_span(start, end, text)` for an exact slice.
  Probe windows and their immediate context must fit a single block. Never put
  an entire large capture into a prompt simply because it was retained.
- For phase 07 use `mapping.tables` and one-based `table.numeric_context(row,
  column)` only after snapshot validation. It returns located cells and the
  literal unit, currency and time markers it recognizes. Inspect the separate
  title and note ranges too. PDF boxes are left, top, right, bottom in page
  points. Unmapped cells and uncertain associations are for inspection only.
  Never quote a serialized row or transfer a header to the next page.
- For phase 10 use `mapping.links` for labels, spans and untrusted destinations.
  Resolve relative destinations separately and reapply authorization, public
  address validation and redirect policy. Converted Markdown has its own input
  digest and cannot establish the original markup.

## Offline retrieval for internal V3 runs

- Use the run owner's `budget.retrieval.score(documents, queries)` for passages,
  discovery or future reference matching. For isolated tests use a context-managed
  `common.retrieval.LocalSearch(retrieval_settings())`. Each row corresponds to
  a document, with one column per distinct query in first occurrence order.
  The status gives the resource fingerprint, mode and reason. An evaluated miss
  earns zero. Missing signals have no weight. If neither engine works, handle
  `RetrievalUnavailable` as a capability failure. A failed lookup says nothing
  about the claim. Only use this interface on appropriately bounded inputs.
- Build with `python scripts/prepare_retrieval.py`. The resource manifest,
  reference vector and NOTICE live in `backend/src/researchassistant/resources/retrieval`.
  Verify the full distribution before packaging. The [base model](https://huggingface.co/BAAI/bge-small-en-v1.5)
  declares MIT. Confirm redistribution rights for the [specific ONNX export](https://huggingface.co/Xenova/bge-small-en-v1.5/tree/ea104dacec62c0de699686887e3f920caeb4f3e3)
  before shipping externally. The exporter does not give a separate license.
  ONNX Runtime 1.20.1 has a macOS 13+ universal wheel. Validate the reference
  vector on each target CPU. Packaged smoke requires both engines.
- Early and final analysis share `agents.v3_passages.PassageTask`. Provide the
  owned snapshot reference, recorded terms, completed preview when available,
  origins and a measured first Analyst template. The assignment freezes
  original offsets, segment and parent sentence IDs, component scores, preview,
  mode, omissions and exact adapter hash. `frozen_request` supplies the identical
  extraction view for repair. Never rebuild it from a search index.
- Passage policy v2 classifies mapped structure before scoring, retains the
  original claim alongside item-specific guidance, and marks mapped block
  boundaries in extraction. The Analyst receives up to six additional selected
  segments (2,048 serialized segment bytes) from the same windows, subject to
  the existing group budget. Historical v1 requests keep their original rendering.
  Capture diagnostics are separate from authorization for alternate acquisition.
- Authorize each physical page through `research.v3_pages.page_work`, including
  the PubMed summary step. Use `execute_pages` for the eligible set, then
  `agents.v3_discovery.prepare_page_scout` with the owned query and page pairs.
  The frozen plan holds ordinary ranks alongside adjusted ranks and excerpt
  digests. Use `enhanced=False` in a separate matched test run for the ordinary
  metadata control. Submit a batch with `scout_batch` and hand its result to
  the rolling capture owner. Recovery reads completed results without replaying
  callback side effects. Discovery text never supplies a capture or quotation.
- Optional fields default off. Freeze `discovery.<provider>.extras`,
  `.capability_verified` and `.price_verified` in ranking settings only after
  confirming account access and no incremental charge under the standard Search
  tariff. [Exa](https://exa.ai/pricing) auto search reserves the existing rounded
  depth rate, with an explicit entitlement for depths over 25
  (`discovery.exa.extended_depth_verified`). Use only [highlights](https://exa.ai/docs/reference/highlights)
  in the same search. [Brave](https://brave.com/search/api/pricing/) web search
  reserves $0.005 per request, including permitted extra snippets. Leave
  `discovery.<provider>.storage` false without verified retention rights.
  [Brave requires a custom plan](https://brave.com/search/api/) for storage.
  Without retained bytes an interrupted page cannot be reconstructed from a
  digest. Stop at that boundary if the original input is unavailable.

## Internal V3 findings

Use the shared early or final passage assignment with
`agents.v3_analysis.analyst_template` for the minimum downstream route and
schema hold. Call `agents.v2_deep_analysis.analyze_v3_sources` with assignments
in priority order and a factory for independent, unbudgeted routed adapters.
Every concrete request is priced and admitted through the same run owner.
Ordinary V2 execution and historical contract-only checkpoints stay separate.

- The Extractor requests inclusive segment IDs. Only continuous selected text
  from one capture block can supply a role. Roles are displayed separately
  in document order. The primary occurrence, proposition, measurement, period,
  scope, kind and assignment determine identity. Attaching another verified
  repetition cannot renumber siblings. Duplicate merging requires matching
  explicit fields, proposition and literal numeric details. Attribution pointers
  bind visible text only. They confer no authority to access a destination.
- Read extraction failures and dropped spans from the attempt or extraction
  issues. A measured, wholly invalid response can consume the second attempt.
  A repair uses the identical adapter input. Each group has one Analyst attempt.
  GroupSchedule freezes the ordered partition, input hashes, bounds and physical
  IDs before work. Use Checkpoint.budget starts and finishes keyed by physical ID
  for receipts, and source/<UUID>/calls and source/<UUID>/tokens for balances.
  A pending intent is never permission to repeat a call.
- Use `storage.v3_projection.read_evidence` for admitted items in frozen order.
  It separates withheld records, unfinished groups, mirror and study warnings.
  The journal remains authoritative. Damage to one derived quote or finding row
  removes that finding from inspection. A broken journal or run identity blocks
  the entire read. Pass `releasing=True` for strict pre-release and export
  checks. Final order additionally checks assessed direction and admission IDs.
  Use only the evidence collection for ranking. Count sources by ID, never by
  group or quotation. Admission makes no study-independence claims.
  Numeric matching is literal and limited to recognized notation. It
  cannot establish truth, causal inference or semantic equivalence.

### Source conditions and review entries

Fresh runs bind Analyst v4 to assignment policy `context_v2`. The Analyst retains
the material condition in its statement. Admission rechecks the mapped occurrence
and carries the exact condition into limitations. Synthesis input v2 checks for
condition loss in the draft and conclusion. Earlier journals retain their policies.
Review entries are read-only projections of withheld findings or extraction issues.
Their quotes require a separate occurrence check. Only admitted findings contribute
to scores, synthesis or export. A review link never adds a second work.

## Internal V3 source ranking

Use `storage.v3_projection.validated(checkpoint)` or `read_evidence(path, run_id)`
for live order. Use `final_order(checkpoint, release_sha256)` to bind the same
projection to the pre-release revision. The journal recomputes the entire
order at write and replay. The enclosing brief's digest remains the release
owner's responsibility. Contract-only assignments without retrieval retain
their historical membership checks.

- Fresh `researchassistant-v3-ranking-v3` preserves the v2 score and recommendation
  criteria and leaves attribution to the finding text. Replay keeps v1 and v2. Iterate
  `recommendations.combined` once per work. Its ordered finding references
  include assessed relationship, integer hundredths and admission binding.
  Resolve each against `evidence` by finding ID and source ID for the actual
  quotes, limitations and search direction. Preserve work warnings and
  `recommendations.limitations`. Shared data never changes the score.
- Index `rankings` by work ID and direction. Each entry holds its one-based
  position, recommendation flag, top contributor IDs, exact score and five
  axis sums in Analyst order. The source is the best contributor's source.
  Each finding retains its own provenance. Use `.display` and `.axes.display`
  for half-up rendering. Use the exact ratio for Director comparisons.
- Assessed support and challenge compete separately. Score ties within a
  work prefer entailment, quality, original primary page and offsets, then
  finding ID. The best three use 60, 25 and 15 divided by the weights present.
  Work ties prefer the leading finding's score, entailment and quality, then
  work ID. Combined order uses each work's best enabled result, followed by
  unscored works in ID order. Source Selection never supplies ranking inputs.

## Internal V3 Director and rounds

Use one `_v3_round_scope` inside `_v3_budget_scope`. The latter owns the database
lock, scheduler, retrieval runtime and accounting until workers drain. The old
Gap Analysis stage name selects the Research Director route for its versioned
prompt. V2 still uses its own Gap Analysis, Governor and four-round contracts.
`V3SearchRequest` accepts the six-round conceptual query family separately.

- Supply a current `Opportunities` projection and complete downstream `Capacity`
  templates. The projection must be safe to call on the worker thread. Use
  `advance` on changes and scheduler wakes, including when a returned future
  completes. An empty startup queue has no review. Depletion or a transition
  can prompt a decision after the four early assessments. Routine reviews use
  five assessed sources and then eight more with material change. The last
  journaled invocation uses an aware timestamp. Only durations use a local
  monotonic clock. Re-evaluate after the 20-second routine cooldown.
- Read `checkpoint.reviews` for frozen inputs, invocations, outcomes and
  invalidations. Only a current `Authorization` can initiate follow-up.
  An AI priority override must name a supplied eligible action and explain why.
  A decision grants no physical transport. Replaying a paid response requires
  matching request identity. Unknown exposure blocks further sends.
- Read `checkpoint.rounds` for `SearchIntentRecord`, `OpenRound` and work
  disposition. Round 1 consumes Planner concepts. Every subsequent round
  consumes a Director decision and uses Search Agent. The model sees saved
  observations and balances. Current admission protects a useful path, then
  checks concrete requests. The owner reserves first-page capacity conservatively.
  Hand a ready `page` result to `prepare_scout` without waiting for other pages.
  Feed eligible survivors into the existing passage and analysis owners.
  `refill` checks assignments and prior ownership before reserving a prefix.
- `register_link` accepts verified, permitted phase 10 targets. A child
  retains its parent's round and direction. A single `ExpansionGrant` can
  cover an explicit second generation. Phase 10 owns target identification,
  deduplication across provider identities and provider-specific quotas.
  `recover` requires a frozen `RecoveryPlan` with at most two permitted
  alternatives recorded in prior observations. Preserve every snapshot and
  use the latest `RecoveryBinding` before assignment.
- Call `complete(ActionDone(...))` only when an action can no longer produce
  assignments. `reconcile` waits for those assignments and physical work.
  `RoundSettled` records its action frontier and progress relative to the
  starting evidence. Compare exact directional ratios against a quarter point.
  An explicit admitted addressed-gap ID retires that gap from further searches.
  Leads and access failures cannot retire it. Two adjacent settled misses stop
  further searches regardless of arrival order. `Stopping` closes new work.
  After drain, `FinalSettlement` records the terminal reason, unresolved gaps
  and completed sources for later release consumers. An unknown outcome
  cannot become an ordinary completed settlement.

## Internal V3 citations and originals

The internal round owner can investigate the current assignment locally and
expand a specified relation. Keep these calls on the locked run. Ordinary
research remains on V2. Use the following boundaries when connecting results
and the product runner.

- Read `checkpoint.pursuits` for parent, context, relation, pointer, target,
  uncertainty and decision. Multiple origins can share one work. Schedule
  only a pursuit with an action, using `prepare_link_scout`, the existing
  Scout batch worker and `capture_link`, then the ordinary evidence pipeline.
  Provider rows and link text cannot serve as quotations.
- `Visits` reconstructs aliases, depths and distinct charges from the journal.
  Freeze local decisions and their actions in one transaction. Screen up to
  100 references, allow six automatic citation seeds with three targets each
  across relations and two separate attributed traces per document. Automatic
  depth is one. One Director extension names a parent and target up to depth
  two. Neither a duplicate nor a restart creates a new allowance.
- Use `citation_permissions` with explicitly cleared storage policies, shared
  provider allowances and native credentials supplied only at dispatch.
  Crossref validates exact bibliographies. OpenAlex supports exact records
  and all three graph directions. PubMed/PMC and OpenCitations support links
  in both directions. Semantic Scholar is fixture-only pending license and
  retention clearance. Consult `providers/v3_citations.py` for pacing and
  ceilings. Recheck terms, prices and eligibility before product activation.
- Read `checkpoint.lookups` for intent, parsed receipts and skip reasons.
  A lookup owns a versioned public request and a shared physical reservation.
  Replay checks the stored bounded response and recomputes the targets.
  Missing outcomes block dispatch. A known failure may supply the previous
  receipt to request another eligible method. Never turn a trace into a search.
- Exact resolution requires a consistent identifier or a unique normalized
  full title, first author and year. Use `original_pairs` for presentation.
  Preserve both citations and independent assessments, even if values,
  denominators, scope or attribution differ.

## Internal V3 publication and source reads

The live-sources route selects the saved family. Its V3 revision binds the database,
manifest status and checkpoint. Cursors bind that revision to the scope and page size.
Live, all and trail reads use the same validated evidence projection. Only admitted
findings appear in usable evidence. Missing study attribution stays unknown.

The round owner publishes a validated `researchassistant-v3-release-v1` publication
inside FinalOrder, with its ranking, evidence and settlement hashes. The terminal
manifest update shares the journal transaction. A rank-only checkpoint cannot
authorize export. Replay reconstructs publication before trusting the text, and
recovery can restore the completion marker without starting research.

## Internal V3 discovery and linked work

The budget owner funds a prefix of the proposed pages. Preserve Planner order
within each provider and direction, taking one query from each lane per pass.
A provider with a one-request limit can otherwise prevent another provider
from receiving its first page. Keep local reference acquisition under the
parent page until its children settle. Resolve existing assignments through
the journal's validated visit table across search directions. Unscreened
metadata cannot establish an alias or merge two assigned works.

### Direct claim search in fresh V3

Use the V3 planner prompt and compiler v5 with the validated provider slots.
Keep the V2 compiler default and historical V3 v4 requests unchanged. The
settled planner response owns provisional scope. Only a confirmed empty search
can justify relaxing an optional restriction during an authorized follow-up.
Freeze generated terms and their originating IDs in the existing discovery
and passage records. Captured text remains the sole source of quotations.

## Fresh execution cutover boundary

Use the same V3 runner for fresh desktop, API and CLI research. Select the
saved run family under the database lock before constructing providers.
Keep V2 stages and model routes together for compatible historical resumes.
The product has no version switch. Save bounded normalized pages for recovery
without granting permission to retain raw provider responses. Unknown
transport outcomes block redispatch. A durable cancellation request prevents
the release transaction from completing the manifest.

## Active V3 SQLite validation

Register a worker only inside retained database ownership, keyed by process,
resolved file and run. Validate a pinned snapshot before admission and after any
migration. Compare database and lock device/inode pairs, the schema cookie and
the same open connection’s data version in each transaction. SQLite excludes
that connection’s own commits from its counter. Independent commits, including
WAL writes, invalidate trust. Reject unexpected changes. A newly recorded
cancellation requires full validation and forecast index rebuilding outside the
writer lock before draining outstanding work. Block new holds and starts.
End ownership after workers drain and close the connection on its own thread.

These checks assume cooperating SQLite writers and the application’s retained
lock protocol. They cannot prove continuity against raw in-place file edits,
forged counters, transient path swaps between checks or a process ignoring
the lock and replacing files during commit. An already dispatched call can
finish after a cancellation. Cold startup and independent inspection still scan
history. Full journal replay remains the authority for checkpoint integrity.

## V3 pre-capture claim fit

Fresh settings bind `scout.claim_fit_v1`, the V3 Scout response schema and versioned
Scout and selection prompts. The saved Scout reason and metadata reference explain
the provisional fit. When capacity is tight, the existing selector can refine the
order within a group using its recorded rationale. A recommendation cannot put a
denial ahead of plausible support in the support lane, or reverse that preference
in the challenge lane. Capture indices stay bound to discovery and decision order.
Neither step sets an analyst label or admits provider text. Fresh runs bind
`source.parallel_v1`. The joint collection keeps its planned Scout owner, while the
item's frozen query identifies the originating capture and assignment action.
One direct Retrieve with an intact excerpt can reserve a separate capture and
downstream pair. Its capture index is 300 plus frozen rank, disjoint from the
ordinary queue and replayable from the saved plan even before physical dispatch.
The ordinary queue numbers winners per originating action after selection so
the protected first slot can go to the winner. After an early read, skip a
contested selector only when reversing all ties under the reviewed claim-fit
sort leaves the entire fallback order unchanged, including backfill.

The coordinator submits independent ready captures to rolling analysis while
retaining frontier positions for returned source IDs. Newly revealed identifiers
wait for earlier claims. Cancellation drains workers before releasing unused
holds and retains unresolved exposure. These changes leave stage limits,
qualification and ranking rules unchanged.

## V3 authorization expiry and reviewed publication

Expired follow-up authority returns to the existing Director trigger and affordability
checks. When an earlier search intent exists for this round, derive the replacement
plan from the new review ID. Capacity recognition uses the same derivation. Never
reuse the stale reservation or send an unknown request again. Unused holds stay
charged against capacity until normal verified retirement.

Fresh settings bind `release.review_required_v1`. Publication requires analyzed
evidence, settled transport and a passed review of the bound draft. The same check
runs on journal reconstruction. Earlier policies still reproduce their historical
limited publications. A missing or failed review leaves the verified sources
available separately. Unknown final transport retains its exposure.

A worker gate timeout identifies a failed attempt to enter an in-process critical
section. Preserve exception types and application sites in handling order, without
messages or source data. A busy error during cancellation cleanup can retain the
cancelled disposition only with cancellation context and no unresolved transport.
A cancelled manifest alone cannot establish that sequence or identify the initiator.
