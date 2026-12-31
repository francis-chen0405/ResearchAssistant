# V3 original-passage comparison · prospective pilot

No live collection has occurred. This pilot is separate from the frozen V2 five-position evaluator. The [panel](claims.tsv) has 24 new claims, including four hard cases (21–24) with no support known to the preparer. This is not a finding of absence. The final column specifies narrower evidence before collection. A different intervention, reversed direction or unrelated outcome is a miss. Free buses cannot establish a ferry effect.

## Before collection

An independent custodian must check private history for overlap and paraphrases, confirm novelty, and seal exact UTF-8 panel, build fingerprints, settings, rubric and randomized order before use. Private novelty remains unverified. No tuning on this panel or substitution of misses. Preserve the rebuild including untracked backend files. Match interpreter, dependencies, retrieval hashes, hardware, locale, local capture service, account tiers, stage models, provider request and cost limits, and resolved settings across V3 arms. Stop on mismatches. Model dollars exclude separate provider charges. Record known charges and outstanding exposure separately.

Use one new database per claim and arm. Randomize within families and balance which V3 runs first (12 each), in short matched time blocks with cold starts and no shared result cache, seed or follow-up input. Record UTC and monotonic submission time. Never resume, rerun an unknown outcome or transfer unused budgets. Freeze visible rankings at 30 and 120 seconds. Retain early finishes, then cooperatively cancel unfinished runs after the last cutoff. Record late settlements only for accounting and completion, never to improve ranks.

## Copyable commands

Offline preparation from the sealed rebuild root. The Git export needs the ignored retrieval assets. Verify them against each manifest. Use a separate private directory per arm.

```sh
umask 077
ROOT="$PWD"
PY="$ROOT/.venv/bin/python"
OLD=$(mktemp -d)
git archive c301d198498cf09a3083e221aabf19060d541e29 backend | tar -xf - -C "$OLD"
R=backend/src/researchassistant/resources/retrieval
cp "$ROOT/$R/tokenizer.json" "$ROOT/$R/model_quantized.onnx" "$OLD/$R/"
PANEL="$ROOT/evaluations/cases/v3_cut_window_v1/claims.tsv"
shasum -a 256 "$PANEL"
PYTHONPATH="$OLD/backend/src" "$PY" -m cli run --help
PYTHONPATH="$ROOT/backend/src" "$PY" -m cli run --help
```

After separate live approval only. Select OLD or ROOT and the assigned ID according to the locked order. Credentials and capture service must already be available. CLI default is focused support. Start the independent stopwatch at submission.

```sh
BUILD="$OLD"
ID=01
CLAIM=$(awk -F '\t' -v id="$ID" '$1 == id {print $3}' "$PANEL")
DB="$(mktemp -d)/pilot.sqlite"
RID=$("$PY" -c 'import uuid; print(uuid.uuid4())')
export PYTHONPATH="$BUILD/backend/src"
printf '%s\n' "$DB" "$RID"
(cd "$BUILD" && "$PY" -m cli run "$CLAIM" --db-path "$DB" --run-id "$RID" \
  --max-tokens 1000000 --max-llm-calls 160 --max-cost-usd 0.20 \
  --metadata-depth 30 --sources-per-direction 10 --text-provider exa \
  --text-provider openalex --seed-expansion --semantic-retrieval \
  --scholarly-search-mode lexical --firecrawl-max-cost-usd 0) &
JOB=$!
```

CLI inspection reports totals. For ranks, sample the following private read-only view in the same shell every five seconds through both cutoffs. Timestamp completion against the submission clock. Use only observations complete by each cutoff, preserve missing samples, and interval-censor first appearance between observations. Never backfill earlier ranks from final output.

```sh
"$PY" - "$DB" "$RID" <<'PY' >> "$DB.samples.jsonl"
import json, sys, time
from pathlib import Path
from uuid import UUID
from researchassistant.storage.v3_transactions import read_checkpoint
from researchassistant.storage.v3_projection import validated
from researchassistant.storage.v3_rows import rows
cp = read_checkpoint(Path(sys.argv[1]), UUID(sys.argv[2]))
items = [r.model_dump(mode="json") for r in rows(cp, validated(cp)) if r.section == "analyzed"]
print(json.dumps(dict(at=time.monotonic(), revision=cp.live.revision, items=items[:3])))
PY
```

Only for a still-running job after 120 s use `"$PY" -m cli cancel-run "$DB" "$RID"`. Then collect `wait "$JOB"` and `"$PY" -m cli inspect-run "$DB" "$RID"`. Preserve the database and receipts privately.

## External arms and judgment

Capture direct Exa, ChatGPT Search and DebateCardAI manually when independently available. Use the identical literal claim as sole input in a fresh session, default search, same clock and observation schedule. Record tier, locale, access, native filters, date, limits, snippet/full-text differences and visible billing. Unknown costs stay unknown. Unavailable tools are excluded and disclosed. External arms match elapsed time only. No retrospective extraction, second queries or hand searches for credit. Bare links count for discovery only.

Keep the first three displayed works per cutoff in original order. Duplicates and absent slots consume positions. Pool originals across arms by DOI, canonical URL, version and underlying work. Keep private rank mappings, snapshot hashes, offsets, surrounding paragraphs, tables, footnotes and speaker metadata. Two reviewers independently see randomized opaque records with claim and context, hiding arm, time, rank and votes. A third blinded judge adjudicates disagreements. Preserve both votes. Reuse the axes in evaluations/v3_quality_axes_v1.py and separately rate source quality (author expertise, methods, access and fit).

A hit requires an exact cuttable passage accurately attributed in context supporting the literal direction, modality, population, comparator, magnitude and conditions. Expert assessments and attributed reports qualify for what the speaker actually says. Do not credit an unseen underlying study. Narrower-only evidence scores separately. Misleading support visible by a cutoff vetoes the hit, including distortion, false attribution and omitted material conditions. Record appropriate abstention separately. Count timeouts without usable evidence, failed arms and missing results as misses. Keep partial source value distinct from completed briefs.

Primary result is hits / 24 at 120 seconds. Repeat at 30 seconds. Count paired wins (only rebuild hits), losses (only comparator hits), ties split both/neither. Report time to first usable passage with censored misses, original discovery, distinct supporting works, qualified findings, false support per claim and passage, quote accuracy, source quality, disagreements, completion, attempts, costs and failures. Keep unknown judgments explicit and withhold unresolved comparisons. Require more wins than losses without worse false support, quote accuracy or source quality before broader validation.
