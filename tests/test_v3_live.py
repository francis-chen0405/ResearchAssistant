"""Offline live pages through the actual mapped-source journal."""

import json
import shutil
import sqlite3
import subprocess
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_mlp3_api import FakeController, FakeServices
from test_v3_findings import proposals, report
from test_v3_grouped import Analyst

from researchassistant.agents.v2_deep_analysis import analyze_v3_sources
from researchassistant.agents.v3_analysis import prepare_groups
from researchassistant.agents.v3_extraction import extract
from researchassistant.agents.v3_group_workers import run_group
from researchassistant.api import api
from researchassistant.contracts.v3_findings import FindingsResponse
from researchassistant.storage import store
from researchassistant.storage.v3_projection import validated


def client() -> TestClient:
    runtime = api.ApiRuntime(controller=FakeController({}), services=FakeServices(), environment={})
    return TestClient(
        api.create_app(runtime, load_keychain_on_start=False, allowed_hosts=("testserver",))
    )


def compile_pages(tmp_path: Path, pages: list[dict]) -> None:
    root = Path(__file__).resolve().parents[1]
    compiler = root / "frontend/node_modules/typescript/bin/tsc"
    if not shutil.which("node") or not compiler.exists():
        pytest.skip("TypeScript toolchain unavailable")
    fixture = tmp_path / "v3.ts"
    fixture.write_text(
        f'import type {{ ApiSchemas }} from "{root}/frontend/lib/generated/api-contracts";\n'
        + f'const pages = {json.dumps(pages)} satisfies ApiSchemas["V3Page"][];'
    )
    subprocess.run(
        [
            "node",
            str(compiler),
            "--strict",
            "--skipLibCheck",
            "--noEmit",
            "--target",
            "ES2022",
            "--module",
            "ESNext",
            "--moduleResolution",
            "bundler",
            str(fixture),
        ],
        check=True,
    )


def test_reverse_live(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "report.db"
    rid = uuid4()
    http = client()
    url = f"/api/research/{rid}/live-sources"
    examples = []

    def get(**params: str) -> dict:
        start = perf_counter()
        response = http.get(url, params={"db_path": str(path), **params})
        print("HTTP", perf_counter() - start, len(response.content))
        assert response.status_code == 200, response.text
        examples.append(response.json())
        return examples[-1]

    assert http.get(url, params={"db_path": str(path)}).status_code == 400
    assert not path.exists()
    with report(path, monkeypatch, rid) as (b, a):
        lead = get()
        assert lead["items"][0]["section"] == "promising"
        assert get(known=lead["revision"])["unchanged"]
        model = Analyst([FindingsResponse(candidates=proposals(a))])
        one, two = prepare_groups(b, a, extract(b, a, model))
        run_group(b, two, model)
        partial = get(known=lead["revision"])
        (row,) = partial["items"]
        assert row["partial"] and row["work_id"] == lead["items"][0]["work_id"]
        assert row["section"] == "analyzed" and len(row["findings"]) == 4
        state = analyze_v3_sources(b, (a,), lambda: model)
        settled = get(known=partial["revision"])
        (item,) = settled["items"]
        assert not item["partial"] and len(item["findings"]) == 8
        assert [f["finding_id"] for f in item["findings"]] == [
            f.finding_id for f in validated(state).recommendations.combined[0].findings
        ]
        assert get(known=settled["revision"], work_id=item["work_id"])["items"] == [item]
        assert len(model.requests) == 3
    queries = []
    original = store._open_read_connection

    def trace(p: Path) -> sqlite3.Connection:
        conn = original(p)
        conn.set_trace_callback(queries.append)
        return conn

    monkeypatch.setattr(store, "_open_read_connection", trace)
    start = perf_counter()
    with store.open_read_only_store(path):
        print("validation", perf_counter() - start, len(queries))
    queries.clear()
    with sqlite3.connect(path) as writer:
        writer.execute("BEGIN IMMEDIATE")
        assert get(known=settled["revision"])["unchanged"]
        print("queries with reserved writer", len(queries))
    copy = tmp_path / "copy.db"
    shutil.copyfile(path, copy)
    copy.replace(path)
    assert not get(known=settled["revision"])["unchanged"]
    compile_pages(tmp_path, examples)
