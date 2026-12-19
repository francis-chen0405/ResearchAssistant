"""Directional order from synthetic admissions and a replayed mapped report."""

import sqlite3
from fractions import Fraction
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from test_v3_findings import proposals, report
from test_v3_grouped import Analyst
from test_v3_handoffs import NOW

from researchassistant.agents.v2_deep_analysis import analyze_v3_sources
from researchassistant.contracts.model_contracts import SourceSnapshot
from researchassistant.contracts.research_directions import ResearchDirection, ResearchDirections
from researchassistant.contracts.research_policy import canonical_v2_artifact_json
from researchassistant.contracts.v3_actions import SourceRef
from researchassistant.contracts.v3_common import V3RunRef, digest
from researchassistant.contracts.v3_evidence import (
    Admission,
    Assessment,
    Axes,
    Candidate,
    QuoteChoice,
)
from researchassistant.contracts.v3_findings import FindingsResponse, Location
from researchassistant.evidence.v3_ranking import VerifiedFinding, rank_evidence
from researchassistant.storage.v3_projection import final_order, read_evidence, validated
from researchassistant.storage.v3_transactions import append, read_checkpoint

BOTH = ResearchDirections(challenge_enabled=True)
RUN = V3RunRef(
    pipeline_identity="researchassistant-v3",
    run_id=uuid4(),
    claim_sha256=digest("claim"),
    execution_sha256=digest("run"),
)


def finding(
    work: str, n: int, score: int | tuple[int, int, int, int, int], relation: str = "supports"
) -> VerifiedFinding:
    sid = UUID(int=ord(work))
    fid = digest(f"{work}/{n}")
    values = (score,) * 5 if isinstance(score, int) else score
    axes = Axes(**dict(zip(Axes.model_fields, values, strict=True)))
    assessment = Assessment(
        finding_id=fid,
        statement="Measured effect.",
        relationship=relation,
        limitations=(),
        axes=axes,
    )
    loc = Location(
        end_id=n + 1,
        start=n * 10,
        end=n * 10 + 5,
        text="trial",
        page=1,
        section=None,
        parent_ids=(),
        before="before",
        after="after",
        tables=(),
    )
    return VerifiedFinding(
        direction=ResearchDirection.SUPPORT,
        source=SourceRef(
            run=RUN, source_id=sid, work_id=work, snapshot_id=sid, snapshot_sha256=digest(body(sid))
        ),
        candidate=Candidate(
            proposition="Measured effect.",
            quotes=(QuoteChoice(role="primary", sentence_id=n + 1, location=loc),),
        ),
        item=Admission(state="admitted", assessment=assessment, binding=fid, ledger_id=uuid4()),
    )


def body(sid: UUID) -> str:
    return f"We used data from trial NCT12345678 for publication {sid.int}."


def ranked(rows: tuple[VerifiedFinding, ...], directions: ResearchDirections = BOTH) -> tuple:
    snapshots = {}
    for row in rows:
        sid = row.source.source_id
        snapshots[sid] = SourceSnapshot(
            run_id=RUN.run_id,
            retrieval_attempt_id=sid,
            snapshot_id=sid,
            source_url=f"https://example.org/{sid.int}",
            retrieved_at=NOW,
            created_at=NOW,
            normalized_text=body(sid),
            snapshot_sha256=digest(body(sid)),
            word_count=len(body(sid).split()),
            truncated=False,
        )
    return rank_evidence(rows, directions, snapshots, ())


def test_math_and_nested_order() -> None:
    rows = (
        finding("a", 0, (5, 4, 5, 4, 3)),
        finding("b", 0, 5),
        finding("b", 1, 4),
        *(finding("c", n, 5 - n) for n in range(4)),
    )
    view, ranks = ranked(rows)
    assert ranked(tuple(reversed(rows))) == (view, ranks)
    assert [w.work_id for w in view.combined] == ["b", "a", "c"]
    assert [r.display for r in ranks] == ["4.71", "4.60", "4.45"]
    assert (ranks[0].numerator, ranks[0].denominator) == (40000, 8500)
    assert len(view.combined[-1].findings) == 4 and len(ranks[-1].finding_ids) == 3
    assert all("NCT12345678" in w.warnings[0] for w in view.combined)
    for r in ranks:
        weighted = sum(n * w for n, w in zip(r.axes.numerators, (40, 20, 25, 10, 5), strict=True))
        assert Fraction(weighted, 100 * r.axes.denominator) == Fraction(r.numerator, r.denominator)


@pytest.mark.parametrize("size", range(7))
def test_cutoff(size: int) -> None:
    works = "abcdef"[:size]
    view, ranks = ranked(tuple(finding(w, 0, 4) for w in reversed(works)))
    assert [w.work_id for w in view.combined] == list(works)
    assert [(r.position, r.recommended) for r in ranks] == [(i, i <= 5) for i in range(1, size + 1)]


def test_exact_order() -> None:
    rows = tuple(
        finding(w, i, (5, 5, 5, 5, q))
        for w, qs in (("a", (5, 5, 2)), ("z", (5, 4, 4)))
        for i, q in enumerate(qs)
    )
    _, ranks = ranked(rows)
    assert [(r.source.work_id, r.numerator, r.display) for r in ranks] == [
        ("z", 49800, "4.98"),
        ("a", 49775, "4.98"),
    ]


def test_mixed_and_context() -> None:
    rows = (
        finding("a", 0, 4),
        finding("b", 0, 3),
        finding("b", 1, 5, "challenges"),
        finding("c", 0, 4, "challenges"),
        finding("d", 0, 5, "qualifies"),
        finding("e", 0, 5, "unresolved"),
    )
    view, ranks = ranked(rows)
    assert [w.work_id for w in view.combined] == list("bacde")
    assert [(r.source.work_id, r.direction.value, r.position, r.recommended) for r in ranks] == [
        ("a", "support", 1, True),
        ("b", "support", 2, True),
        ("b", "challenge", 1, True),
        ("c", "challenge", 2, True),
    ]
    support, only = ranked(rows, ResearchDirections())
    assert only == ranks[:2]
    assert [w.work_id for w in support.combined] == list("abcde")
    assert len(support.combined[1].findings) == 2
    assert support.combined[2].findings[0].relationship == "challenges"
    assert support.combined[1].findings[0].relationship == "challenges"
    assert only[1].display == "3.00"


def test_replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "order.db"
    rid = uuid4()
    with report(path, monkeypatch, rid) as (b, a):
        model = Analyst([FindingsResponse(candidates=proposals(a))])
        state = analyze_v3_sources(b, (a,), lambda: model)
        order = final_order(state, digest("brief"))
        assert order.rankings == read_evidence(path, rid).rankings
        assert order.recommendations == validated(state).recommendations
        reversed_groups = state.model_copy(
            update={"settlements": tuple(reversed(state.settlements))}
        )
        assert final_order(reversed_groups, digest("brief")) == order
        (rank,) = order.rankings
        assert rank.position == 1 and rank.recommended
        assert rank.direction == ResearchDirection.CHALLENGE
        assert len(order.recommendations.combined[0].findings) == 8
        assert len(rank.finding_ids) == 3
        for manifest in (None, order.recommendations.model_copy(update={"combined": ()})):
            with pytest.raises(ValueError, match="ranking"):
                append(path, b.run, order.model_copy(update={"recommendations": manifest}), NOW)
        for changes in ({"numerator": rank.numerator - 1}, {"recommended": False}, {"position": 2}):
            forged = order.model_copy(update={"rankings": (rank.model_copy(update=changes),)})
            with pytest.raises(ValueError, match="ranking"):
                append(path, b.run, forged, NOW)
        append(path, b.run, order, NOW)
        assert read_checkpoint(path, rid).release == order
        assert read_evidence(path, rid, releasing=True).rankings == order.rankings

    # Replay must recompute even if the saved envelope checksum was also replaced.
    payload = canonical_v2_artifact_json(forged)
    with sqlite3.connect(path) as conn:
        trigger = conn.execute(
            "SELECT sql FROM sqlite_master WHERE name='v3_journal_immutable_update'"
        ).fetchone()[0]
        conn.execute("DROP TRIGGER v3_journal_immutable_update")
        conn.execute(
            "UPDATE v3_journal SET payload_json=?,payload_sha256=? WHERE artifact_key='release'",
            (payload, digest(payload)),
        )
        conn.execute(trigger)
    with pytest.raises(ValueError, match="ranking"):
        read_checkpoint(path, rid)


def test_half_up_and_tie_breaks() -> None:
    # 4.925 rounds up even when the last retained digit is even.
    rows = (finding("x", 0, 5), finding("x", 1, 5), finding("x", 2, (5, 5, 3, 5, 5)))
    view, (rank,) = ranked(rows)
    assert rank.display == "4.93"
    assert rank.axes.display == ("5.00", "5.00", "4.70", "5.00", "5.00")
    assert view.combined[0].findings[2].display == "4.50"
    # Equal scores prefer entailment, quality, then earliest primary location.
    rows = (
        finding("a", 0, 4),
        finding("a", 1, (5, 2, 4, 4, 4)),
        finding("a", 2, (5, 3, 4, 2, 4)),
        finding("a", 3, (5, 3, 4, 2, 4)),
    )
    view, (rank,) = ranked(tuple(reversed(rows)))
    assert rank.finding_ids == tuple(rows[i].item.finding_id for i in (2, 3, 1))
    assert view.combined[0].findings[-1].finding_id == rows[0].item.finding_id
    _, ranks = ranked(
        (finding("a", 0, 4), finding("b", 0, (5, 2, 4, 4, 4)), finding("c", 0, (5, 3, 4, 2, 4)))
    )
    assert [r.source.work_id for r in ranks] == list("cba")


def test_verified_mirror_and_partial_recomputation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from test_v3_findings import outcome

    from researchassistant.contracts.v3_evidence import Settlement
    from researchassistant.evidence.v3_admission import FindingPolicy

    with report(tmp_path / "mirror.db", monkeypatch, uuid4()) as (b, a):
        model = Analyst([FindingsResponse(candidates=proposals(a)[:1])])
        state = analyze_v3_sources(b, (a,), lambda: model)
        original = validated(state)
        # A second source record with its own IDs and the same verified body.
        source = a.source.model_copy(update={"source_id": uuid4(), "work_id": "copy"})
        copy = a.model_copy(update={"source": source})
        extraction = outcome(copy, proposals(copy)[:1]).result
        policy = FindingPolicy(copy, extraction)
        assessment = original.evidence[0].item.assessment.model_copy(
            update={"finding_id": extraction.finding_ids[0]}
        )
        settlement = Settlement(group=extraction.groups[0], items=(policy.decide(assessment),))
        assert isinstance(settlement.items[0], Admission)
        duplicate = state.model_copy(
            update={
                "assignments": (a, copy),
                "extractions": (*state.extractions, extraction),
                "settlements": (settlement, *state.settlements),
            }
        )
        view = validated(duplicate)
        assert view.mirrors == ((a.source.source_id, source.source_id),)
        assert (
            view.recommendations == original.recommendations and view.rankings == original.rankings
        )
        assert view.evidence == original.evidence
        damaged = validated(state, damaged=frozenset({original.evidence[0].item.finding_id}))
        assert not damaged.rankings and not damaged.recommendations.combined
