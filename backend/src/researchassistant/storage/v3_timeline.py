"""Public activity counts from an already validated checkpoint."""

import json
from collections import Counter, defaultdict
from typing import Literal

from researchassistant.contracts.v3_common import V3Model
from researchassistant.contracts.v3_director import Invalidation, ReviewIntent, ReviewResult
from researchassistant.contracts.v3_transition import (
    FinalSettlement,
    OpenRound,
    RoundSettled,
)
from researchassistant.providers.v3_budget import Stage
from researchassistant.storage.v3_checkpoint import Checkpoint


class V3Activity(V3Model):
    stage: Stage
    active: int
    completed: int
    failed: int
    unknown: int


class V3RoundActivity(V3Model):
    number: int
    settled: bool
    activities: tuple[V3Activity, ...]
    decision: Literal["targeted", "broad", "continue", "stop"] | None
    semantic: bool
    access_denied: int


class V3Timeline(V3Model):
    rounds: tuple[V3RoundActivity, ...]
    finalizing: bool
    released: bool
    review_token_shortfall: int | None


def _review_token_shortfall(state: Checkpoint) -> int | None:
    """Historical reviews saved balances at briefing time, before dispatch."""
    last = next((e for e in reversed(state.reviews) if isinstance(e, ReviewResult)), None)
    if (
        not last
        or last.rejected != "budget"
        or any(s.quote.work.owner == last.review_id for s in state.budget.starts)
    ):
        return None
    intent = next(
        (e for e in state.reviews if isinstance(e, ReviewIntent) and e.review_id == last.review_id),
        None,
    )
    route = next(
        (r for r in state.identity.settings.routes if r.stage == "research_director"), None
    )
    if not intent or not route:
        return None
    try:
        rows = json.loads(intent.briefing.view.budget)["balances"]
        remaining = next(int(b["remaining"]) for b in rows if b["resource"] == "model/tokens")
    except (ValueError, KeyError, TypeError, StopIteration, OverflowError):
        return None
    deficit = intent.input_bound + route.completion_tokens - remaining
    return deficit if deficit > 0 else None


def timeline(state: Checkpoint, *, evidence: bool) -> V3Timeline:
    finishes = {f.physical_id: f for f in state.budget.finishes}
    settled = {e.progress.round_number for e in state.rounds if isinstance(e, RoundSettled)}
    opened = {e.number for e in state.rounds if isinstance(e, OpenRound)}
    final = next((e for e in state.rounds if isinstance(e, FinalSettlement)), None)
    invalid = {e.review_id for e in state.reviews if isinstance(e, Invalidation)}
    decisions = {
        e.authorization.origin_round: e.authorization.decision.intent
        for e in state.reviews
        if isinstance(e, ReviewResult) and e.authorization and e.review_id not in invalid
    }
    semantic = {p.round_number for p in state.discovery if p.status and p.status.mode != "keyword"}
    counts: dict[int, dict[Stage, Counter[str]]] = defaultdict(lambda: defaultdict(Counter))
    denied: Counter[int] = Counter()
    for start in state.budget.starts:
        work = start.quote.work
        n = work.round_number
        finish = finishes.get(start.physical_id)
        bucket = counts[n][work.stage]
        if finish is None:
            bucket["active"] += 1
        elif finish.state == "unknown":
            bucket["unknown"] += 1
        elif finish.state == "completed":
            bucket["completed"] += 1
        else:
            bucket["failed"] += 1
            if work.stage == "capture" and finish.result_json == "inaccessible":
                denied[n] += 1

    # A denied review has no physical request. Do not label it skipped.
    intents = {
        e.review_id: e.briefing.round_number for e in state.reviews if isinstance(e, ReviewIntent)
    }
    dispatched = {
        s.quote.work.owner for s in state.budget.starts if s.quote.work.stage == "research_director"
    }
    for review in state.reviews:
        if (
            isinstance(review, ReviewResult)
            and review.rejected
            and review.review_id not in dispatched
        ):
            counts[intents[review.review_id]]["research_director"]["failed"] += 1
    return V3Timeline(
        review_token_shortfall=_review_token_shortfall(state),
        rounds=tuple(
            V3RoundActivity(
                number=n,
                settled=n in settled,
                activities=tuple(
                    V3Activity(
                        stage=stage,
                        active=c["active"],
                        completed=c["completed"],
                        failed=c["failed"],
                        unknown=c["unknown"],
                    )
                    for stage, c in counts[n].items()
                ),
                decision=decisions.get(n),
                semantic=n in semantic,
                access_denied=denied[n],
            )
            for n in sorted(opened | counts.keys())
        ),
        finalizing=bool(
            final
            and evidence
            and not state.release
            and final.reason not in {"unknown", "cancelled", "invalid", "failure"}
        ),
        released=bool(state.release and state.release.publication),
    )
