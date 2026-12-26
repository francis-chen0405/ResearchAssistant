"""The internal composition uses simulated credentials and a disposable profile."""

from pathlib import Path

from fastapi.testclient import TestClient
from test_mlp3_api import FakeController, FakeServices

from researchassistant.api.application import create_app
from researchassistant.api.dependencies import ApiDependencies
from researchassistant.api.runtime import ApiRuntime
from researchassistant.platform_support.credential_store import ProviderCredentials
from researchassistant.platform_support.desktop_settings import read_v3_preferences
from researchassistant.providers.llm import LLMStage
from researchassistant.providers.model_choices import V3StageModelSelections
from researchassistant.providers.v2_routing import V2RoutingConfig
from researchassistant.runtime.cli import parse_v3_settings


def _client(path: Path, saved: list[ProviderCredentials]) -> TestClient:
    env = {
        "EXA_API_KEY": "fake-exa",
        "SERPER_API_KEY": "fake-serper",
        "LUNA_API_KEY": "fake-openai",
    }
    runtime = ApiRuntime(
        controller=FakeController(env),
        services=FakeServices(),
        environment=env,
        credential_saver=saved.append,
    )
    dependencies = ApiDependencies(
        v3_preferences_path=path,
        default_db_path=path.with_suffix(".sqlite3"),
        prepare_default_database=lambda: path.with_suffix(".sqlite3"),
    )
    return TestClient(
        create_app(
            runtime,
            load_keychain_on_start=False,
            allowed_hosts=("testserver",),
            dependencies=dependencies,
        )
    )


def test_api_and_cli_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "prefs.json"
    saved: list[ProviderCredentials] = []
    with _client(path, saved) as client:
        options = client.get("/api/model-options").json()
        assert len(options["choices"]) == 22
        assert len(options["citation_providers"]) == 5
        availability = {cap["id"]: cap["available"] for cap in options["citation_providers"]}
        assert availability == {
            "crossref": True,
            "openalex": True,
            "pubmed_pmc": True,
            "opencitations": True,
            "semantic_scholar": False,
        }
        assert all(cap["reason"] for cap in options["citation_providers"])
        initial = client.get("/api/preferences").json()
        assert (
            initial["stageModels"]
            == options["defaults"]
            == {
                key: "gpt-6-luna-high" if key in ("scout", "extractor") else "gpt-6-luna-xhigh"
                for key in (
                    "planner",
                    "scout",
                    "research_director",
                    "search_agent",
                    "source_selection",
                    "extractor",
                    "analyst",
                )
            }
        )
        partial = {key: value for key, value in initial.items() if key != "citationProviders"}
        assert client.post("/api/preferences", json=partial).status_code == 422
        assert not path.exists() and not initial["citationProviders"]
        path.write_text('{"interface":{"settingsVersion":"research-settings-1","revision":0}}')
        before = path.read_bytes()
        assert client.get("/api/preferences").status_code == 503
        assert client.post("/api/preferences", json=initial).status_code == 503
        assert path.read_bytes() == before
        path.unlink()
        selected = parse_v3_settings(
            [
                "--text-provider",
                "exa",
                "--text-provider",
                "serper",
                "--citation-provider",
                "openalex",
                "--no-semantic-retrieval",
                "--model",
                "research_director=gpt-6.1-terra-max",
                "--model",
                "extractor=mimo-v2.6-flash",
            ],
            read_v3_preferences(path).interface,
        )
        assert selected.useExa and selected.useSerper and not selected.useOpenAlex
        assert not selected.semanticRetrieval and not selected.useSerpSearch
        assert selected.citationProviders == ("openalex",)
        body = selected.model_dump(mode="json")
        check = {
            "stage_models": body["stageModels"],
            "use_exa": True,
            "use_serper": True,
            "use_openalex": False,
            "use_serpsearch": False,
        }
        status = client.post("/api/configuration/check", json=check).json()
        assert status["stage_checks"][5]["resource"] == "credential"
        assert "fake-" not in str(status) and not saved
        result = client.post(
            "/api/credentials",
            json={"stage_models": body["stageModels"], "mimo_api_key": "fake-mimo"},
        )
        assert result.status_code == 200 and "fake-" not in result.text and len(saved) == 1
        checked = client.post("/api/configuration/check", json=check).json()
        assert checked["configured"] and "fake-" not in str(checked)
        assert client.post("/api/preferences", json=body).json() == {**body, "revision": 1}
        assert client.post("/api/preferences", json=initial).status_code == 409
        assert "fake-" not in path.read_text()
        start = client.post("/api/research/start", json={"raw_claim": "Example"})
        assert start.status_code == 200
        assert start.json()["started"] and start.json()["classification"] == "starting"
        assert not path.with_suffix(".sqlite3").exists()
    with _client(path, saved) as restarted:
        restored = restarted.get("/api/preferences").json()
        assert restored == {**body, "revision": 1}
        models = V3StageModelSelections.model_validate(restored["stageModels"])
        route = V2RoutingConfig.from_environment(
            {"LUNA_API_KEY": "fake", "MIMO_API_KEY": "fake"},
            repository_revision="fixture",
            stage_models=models,
        ).preflight()
        assert route.for_stage(LLMStage.GAP_ANALYSIS).physical_model == "gpt-6.1-terra"
        assert route.for_stage(LLMStage.GAP_ANALYSIS).logical_alias.value.endswith("-max")


def test_invalid_hydration_and_retired_replacement(tmp_path: Path) -> None:
    path = tmp_path / "prefs.json"
    path.write_text("{")
    with _client(path, []) as client:
        assert client.get("/api/preferences").status_code == 503 and path.read_text() == "{"
        path.write_text(
            '{"interface":{"stageModels":{"gap_analysis":"gpt-5.6-terra-high","scout":"mimo-v2.6-pro"}}}'
        )
        before = path.read_bytes()
        old = client.get("/api/preferences").json()
        assert old["stageModels"]["research_director"] == "gpt-5.6-terra-high"
        assert client.post("/api/preferences", json=old).status_code == 422
        old["stageModels"]["research_director"] = "gpt-6.2-sol-none"
        assert client.post("/api/preferences", json=old).status_code == 422
        assert path.read_bytes() == before
        old["stageModels"]["research_director"] = "gpt-6.2-sol-max"
        check = client.post(
            "/api/configuration/check", json={"stage_models": old["stageModels"]}
        ).json()
        assert check["stage_checks"][2]["status"] == "blocked"
        assert "16,384" in check["stage_checks"][2]["message"]
        old["stageModels"]["research_director"] = "gpt-6-luna-xhigh"
        assert (
            client.post("/api/preferences", json=old).json()["stageModels"]["scout"]
            == "mimo-v2.6-pro"
        )
