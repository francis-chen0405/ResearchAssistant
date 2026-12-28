"""Live to terminal to historical parity, with fake transports."""

import sqlite3
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from time import perf_counter
from typing import Any
from uuid import uuid4
from xml.etree.ElementTree import fromstring
from zipfile import ZipFile

import pytest
import test_v3_coordinator as rounds
import test_v3_grouped as grouped
from pypdf import PdfReader
from test_v3_coordinator import admit, next_round, session
from test_v3_findings import proposals
from test_v3_handoffs import NOW
from test_v3_live import client, compile_pages

from researchassistant.agents.v3_analysis import prepare_groups
from researchassistant.agents.v3_extraction import extract
from researchassistant.agents.v3_group_workers import run_group
from researchassistant.api.live_history import history
from researchassistant.api.live_service import LiveResearchController
from researchassistant.contracts.research_policy import canonical_v2_artifact_json
from researchassistant.contracts.v3_actions import Assignment
from researchassistant.contracts.v3_common import digest
from researchassistant.contracts.v3_findings import FindingsResponse
from researchassistant.evidence import brief_export
from researchassistant.evidence.brief_export import BriefExportFormat, export_released_brief
from researchassistant.providers.llm import LLMStage, V2CancellationRequested
from researchassistant.providers.v3_admission import RunBudget
from researchassistant.runtime.cli import _inspect_run_command
from researchassistant.storage import v3_transactions
from researchassistant.storage.run_cancellation import request_run_cancellation
from researchassistant.storage.v3_release import compile_release
from researchassistant.storage.v3_transactions import read_checkpoint, restore_terminal


@pytest.mark.slow
def test_parity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "six.db"
    rid = uuid4()
    http = client()
    url = f"/api/research/{rid}/live-sources"

    def get(**params: str) -> dict:
        result = http.get(url, params={"db_path": str(path), **params})
        assert result.status_code == 200, result.text
        return result.json()

    with session(path, rid) as (o, roles):
        first = next_round(o, 1)
        with pytest.raises(ValueError, match="settled"):
            o.release()
        admit(o, first)
        original = grouped.judgment

        def support(fid: str) -> dict[str, Any]:
            return {**original(fid), "relationship": "supports"}

        stages: list[dict] = []

        def split(
            budget: RunBudget,
            assignments: tuple[Assignment, ...],
            provider: Callable[[], grouped.Analyst],
        ) -> None:
            (assignment,) = assignments
            stages.append(get())
            model = provider()
            model.outputs = [FindingsResponse(candidates=proposals(assignment))]
            first, second = prepare_groups(budget, assignment, extract(budget, assignment, model))
            run_group(budget, second, model)
            stages.append(get())
            run_group(budget, first, model)
            stages.append(get())

        with monkeypatch.context() as patch:
            patch.setattr(rounds, "analyze_v3_sources", split)
            patch.setattr(grouped, "judgment", support)
            admit(o, next_round(o, 2), sections=10)
        lead, partial, finished = [
            next(r for r in page["items"] if r["work_id"] == "report-2") for page in stages
        ]
        assert lead["section"] == "promising" and not lead["rankings"]
        assert partial["partial"] and len(partial["findings"]) == 4
        assert not finished["partial"] and len(finished["findings"]) == 8
        assert finished["rankings"][0]["score"] == "4.65"
        assert finished["rankings"][0]["position"] == 1
        for n in range(3, 7):
            monkeypatch.setattr(grouped, "judgment", support if n % 2 == 0 else original)
            admit(o, next_round(o, n))
        live = get()
        assert live["metrics"]["rounds"] == 6
        assert len(live["items"]) == 6
        assert live["items"][0] == finished
        assert {f["relationship"] for row in live["items"] for f in row["findings"]} == {
            "supports",
            "challenges",
        }
        assert any(r["recommended"] for row in live["items"] for r in row["rankings"])
        page = get(limit="2")
        more = get(cursor=page["next_cursor"], limit="2")
        assert more["items"] == live["items"][2:4]
        calls = roles.calls.copy()
        start = perf_counter()
        assert o.reconcile().reason == "six_rounds"
        print("reconciliation", perf_counter() - start)
        expected = compile_release(read_checkpoint(path, rid))
        forged = expected.model_copy(
            update={"publication": expected.publication.model_copy(update={"text": "Forged"})}
        )
        with pytest.raises(ValueError, match="publication differs"):
            v3_transactions.append(path, o.budget.run, forged, NOW)
        assert read_checkpoint(path, rid).release is None
        complete = v3_transactions._complete

        def interrupt(conn: sqlite3.Connection, owner: str, timestamp: str) -> None:
            complete(conn, owner, timestamp)
            raise RuntimeError("interrupted before commit")

        with monkeypatch.context() as patch:
            patch.setattr(v3_transactions, "_complete", interrupt)
            with pytest.raises(RuntimeError, match="before commit"):
                o.release()
        assert read_checkpoint(path, rid).release is None
        final_calls = roles.calls.copy()
        assert final_calls == calls + Counter({LLMStage.SYNTHESIZER: 1, LLMStage.REVIEWER: 1})
        start = perf_counter()
        order = o.release()
        print("publication", perf_counter() - start)
        assert roles.calls == final_calls  # Reuse the persisted final-stage results.
        assert order.review_status == "passed"
    assert (
        http.get(
            url, params={"db_path": str(path), "cursor": page["next_cursor"], "limit": 2}
        ).status_code
        == 409
    )
    terminal = get()
    assert terminal["released"] and terminal["items"] == live["items"]
    assert [r["work_id"] for r in live["items"]] == [
        r.work_id for r in order.recommendations.combined
    ]
    status = LiveResearchController(environment={}).snapshot(path, rid)
    assert status.classification == "released" and status.final_brief == order.publication.text
    assert digest(status.final_brief) == order.release_sha256
    assert _inspect_run_command(path, rid) == 0
    assert history(path)[0].status == "completed"
    compile_pages(tmp_path, [*stages, page, more, live, terminal])
    render = brief_export._render_export

    def timed(brief: str, metadata: brief_export.BriefExportMetadata) -> bytes:
        begin = perf_counter()
        data = render(brief, metadata)
        print("layout", perf_counter() - begin)
        return data

    monkeypatch.setattr(brief_export, "_render_export", timed)
    for fmt, ext in zip(BriefExportFormat, ("md", "pdf", "docx"), strict=True):
        dest = tmp_path / f"output.{ext}"
        start = perf_counter()
        result = export_released_brief(path, str(rid), dest, fmt, generated_at=NOW)
        print(fmt, perf_counter() - start, dest.stat().st_size)
        assert result.metadata.rendered_brief_hash == order.release_sha256
        if ext == "md":
            text = dest.read_text()
            assert text.endswith(status.final_brief)
        elif ext == "pdf":
            pages = PdfReader(dest).pages
            assert len(pages) > 1
            text = "\n".join(p.extract_text() for p in pages)
        else:
            with ZipFile(dest) as z:
                text = "\n".join(fromstring(z.read("word/document.xml")).itertext())
        for row in live["items"]:
            for finding in row["findings"]:
                for quote in finding["quotes"]:
                    assert " ".join(quote["text"].split()) in " ".join(text.split())
    identity = read_checkpoint(path, rid).identity
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE runs SET status='running', completed_at=NULL")
    assert not get()["released"]
    restore_terminal(path, identity)
    assert get() == terminal

    forged = order.model_copy(
        update={
            "publication": order.publication.model_copy(update={"text": "forged"}),
            "release_sha256": digest("forged"),
        }
    )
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
    dest = tmp_path / "forged.md"
    with pytest.raises(ValueError):
        export_released_brief(path, str(rid), dest, BriefExportFormat.MARKDOWN, generated_at=NOW)
    assert not dest.exists()


@pytest.mark.slow
def test_settled_release_rejects_durable_cancellation(tmp_path: Path) -> None:
    path, rid = tmp_path / "cancel-settled.db", uuid4()
    with session(path, rid) as (o, _):
        for n in range(1, 7):
            admit(o, next_round(o, n))
        assert o.reconcile().reason == "six_rounds"
        request_run_cancellation(path, rid, requested_at=NOW)
        with pytest.raises(V2CancellationRequested, match="cancellation requested"):
            o.release()
        assert read_checkpoint(path, rid).release is None


def test_cancelled_no_publication(tmp_path: Path) -> None:
    path, rid = tmp_path / "cancel.db", uuid4()
    with session(path, rid) as (o, roles):
        o.stop("cancelled", "Cancelled by user")
        with pytest.raises(ValueError, match="settled"):
            o.release()
        assert o.director.checkpoint().release is None
        assert not roles.calls
    status = LiveResearchController(environment={}).snapshot(path, rid)
    assert status.classification == history(path)[0].status == "cancelled"
    assert status.final_brief is None


def test_completion_rejects_durable_cancellation_and_rolls_back() -> None:
    conn = sqlite3.connect(":memory:")
    conn.executescript("""
        CREATE TABLE runs (run_id TEXT, status TEXT, current_stage TEXT,
                           updated_at TEXT, completed_at TEXT);
        CREATE TABLE run_cancellations (run_id TEXT);
        CREATE TABLE publication (run_id TEXT);
        INSERT INTO runs (run_id, status) VALUES ('cancelled', 'running'), ('valid', 'running');
        INSERT INTO run_cancellations VALUES ('cancelled');
    """)
    with pytest.raises(ValueError, match="cancellation requested"), conn:
        conn.execute("INSERT INTO publication VALUES ('cancelled')")
        v3_transactions._complete(conn, "cancelled", "2026-01-01")
    assert conn.execute("SELECT * FROM publication").fetchall() == []
    assert conn.execute("SELECT status FROM runs WHERE run_id='cancelled'").fetchone() == (
        "running",
    )
    with conn:
        conn.execute("INSERT INTO publication VALUES ('valid')")
        v3_transactions._complete(conn, "valid", "2026-01-01")
    assert conn.execute("SELECT status FROM runs WHERE run_id='valid'").fetchone() == ("completed",)
    conn.close()
