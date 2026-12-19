# V3 offline comparison protocol 1

Frozen before product changes. Phase 01 checks mechanics only. Phase 12B may compare
eligible pairs after integration. Historical allowances convey no permission.

## Replay and custody

From the repo root with the baseline development dependencies, run

```sh
.venv/bin/python -m evaluations.v3_baseline --replay
.venv/bin/python -m evaluations.v3_baseline --rebuild /tmp/v2-fresh.json
```

The second command also runs the fixture and requires a new output path. The default
without arguments checks the lock and protected inputs. Keep the pinned Git object
(or export it once with the following command and pass that tar as `--archive PATH`).
Use a separate environment from the archived backend and its desktop constraints if
dependencies change. Use the recorded interpreter and TLS policy for exact runtime
identity. A different host can check output equality but cannot attest matched conditions.

```sh
git archive --format=tar 674101985d4b6cc69135102074d05cdd4368d7d2 backend desktop evaluations frontend scripts tests > /tmp/ra-v2.tar
```

Keep this directory, the three evaluation modules, their regression and all named
protected files intact. Add new versions alongside them. Capture is the original
environment observation. The manifest binds every archive group, fixture producers,
prompts, locks, inputs, protocol and expected output. Runtime paths and measurement
times are excluded. Only the private temporary export runs. Fixture depth 50, target
20 and Exa alone exercise explicit settings, independent of Standard defaults.
Fake request accounting and raw HTTP receipts are different. Missing evidence stays
null. No synthetic data, old results, self-grades or missing transport lineage may
be promoted to observed quality. Preserve synthetic, replay and human judgment
origins separately for each input, receipt, assessment and decision.

## Panel lock

Use the ordered families in the manifest and the allocation in `evaluations/v3_protocol.py`.
Each family gets support only, challenge only, then both. Rotate quantitative, causal,
comparative and policy by zero-based family plus case index modulo four in each split.
Even families start both-direction reads with support, odd with challenge. Use identical
slots across arms. The 30 development claims estimate variability only. The separate
36 acceptance slots span twelve new families. Never move paraphrases, tune on held-out
outputs, substitute failures or pool the pilot with acceptance.

No reviewed panel exists. Before collection, an independent custodian checks family
membership, novelty, related wording, exact UTF-8 claims and assignments. Keep reviews
and claims private. For each allocated slot supply a Case with original claim and
nonempty signed review bytes. Save the canonical seal from seal(cases,
origin="human_judgment") and its SHA-256 in independent immutable custody before
unblinding. Verify the signature and trusted digest with verify_panel before loading
either arm. The hash detects substitution, never reviewer authenticity. The synthetic
seal only tests the interface. Separately seal arm versions, exact handoffs, display
order, raw receipt digests, exposure and missingness before scoring.

## Reading and independent review

Freeze actual displayed source ranks and nested finding order. Ties retain display
order. Filter by assessed relationship, independent of search intent. Flatten each
lane source-first, then finding-first within a source. Read exactly five positions per
claim, alternating enabled lanes from the locked first lane (also fifth). Single lanes
get five. An absent position, failed arm or duplicate consumes its slot for zero
credit. Never refill or skip ahead. Keep all failures in denominators, including timeouts
and sparse cases. Record correct abstention, unsupported interpretation, neutral,
mixed and off-direction context separately. Unknown judgments contribute [0,1] each
and block a point claim. Missing inventories are unknown, distinct from known empty
outputs. Count a distinct proposition once per claim, even across mirrors or lanes.

Two independent human reviewers see randomized opaque IDs, the claim, text, locators
and necessary context with system, arm, rank and model grades hidden. Credit requires
all of exact verified quotation and attribution, correct interpretation including
population, comparison, causality, magnitude and qualifications, direct usefulness
for the claim and a distinct result. Preserve both votes, disagreement and blinded
third-person adjudication. Independently report five displayed sources per enabled
direction (one credit per unique work with any qualifying finding, same missing-slot
rule) and unique verified study IDs. Unresolved lineage stays unknown.

## Paired comparison and gates

Compare pinned V2 and integrated V3. Diagnostics use ranking alone on identical
assessments, retrieval on identical captures at equal input limits (BM25, BGE-only,
hybrid), metadata versus richer excerpts, capture coverage, citation yield, retries,
forecast errors and abandoned late work. If feasible separately meter BGE-small,
MiniLM and BGE-base. No reread arm, inferred historical axes or unavailable-arm proxies.

Match exact claims, directions, providers, access, quotas, effort, timers, caps and
reading depth. Use the frozen seven stage routes (Director inherits Gap effort),
Standard depth 30, target 10, lexical, expansion on, SERP Search, Exa, OpenAlex and
Crossref metadata as in desktop defaults. Use the corresponding pinned depth-30
provider ceilings. Match acquisition access and exclude unmatched optional services
from the primary comparison. Keep $0.20, 160 model attempts and 1,000,000 tokens
per run, source limits and all tighter gates, V2 up to four rounds and V3 up to six.
No live work authorized. Report every pair, actual calls, model and external totals,
per-pair spending distributions and unknown reservations. Each aggregate realized
USD total must be within 5% inclusive of its V2 counterpart, zero matches only zero.
Use decimal amounts. Incomplete or incomparable metering blocks a spend verdict.

Primary is the mean useful count out of five across all acceptance claims. Report
paired absolute changes, bounds and ratio of means. Zero baseline gives absolute
change only. Unknown denominators stay null. Above 2.5 in V2, doubling is impossible
on this scale. Flag it before tuning and keep this metric. Use 10,000 paired topic
family cluster bootstrap draws with Python Random(20261212), sampling twelve family
indices with replacement via randrange per draw, retaining every claim and both arms.
Use nearest-rank 2.5% and 97.5% percentiles, report undefined ratios separately.
Require the complete twelve independent families and at least 9,500 defined draws
for confidence. Demonstrated doubling requires lower ratio bound at least 2, no
material scoring or cost gaps, matched spend and intact provenance and controls.

Measure equivalent builds on the same Mac, cold and warm separately, alternating arm
order by family parity. Include startup through terminal settlement and drain, failed
pairs and timeouts. Report first admitted and first independently useful time, median
and nearest-rank p95 end-to-end seconds, peak simultaneous process-tree RAM, installed
bytes, transient indexes, persistent growth, CPU, worker waits, crash recovery,
quotation integrity and duplicate studies. Require median at most 1.25 times matched
V2, added peak below 500,000,000 bytes and installed delta below 250,000,000 bytes
in each applicable condition. Historical timing is context only. Missing measurements
remain untested. Provenance or spending-control regressions block acceptance.
