"""Local workers must not inherit provider credentials."""

import subprocess

import pytest

from researchassistant.providers import bounded_resolver, normalization


@pytest.mark.parametrize("worker", ["dns", "pdf"])
def test_local_worker_environment_excludes_api_keys(
    monkeypatch: pytest.MonkeyPatch, worker: str
) -> None:
    monkeypatch.setenv("LUNA_API_KEY", "secret")
    monkeypatch.setenv("EXA_API_KEY", "secret")
    monkeypatch.setenv("RA_RUNTIME_SETTING", "preserved")
    observed: list[dict[str, str]] = []

    class StopBeforeSpawn(BaseException):
        pass

    def capture_environment(*args: object, **kwargs: object) -> None:
        environment = kwargs["env"]
        assert isinstance(environment, dict)
        observed.append(environment)
        raise StopBeforeSpawn

    monkeypatch.setattr(subprocess, "Popen", capture_environment)
    with pytest.raises(StopBeforeSpawn):
        if worker == "dns":
            bounded_resolver.resolve_host_addresses("generated.example", timeout=2)
        else:
            normalization.normalize_pdf(b"fixture", deadline_seconds=2)
    assert len(observed) == 1
    assert observed[0]["RA_RUNTIME_SETTING"] == "preserved"
    assert not any(key.upper().endswith("_API_KEY") for key in observed[0])
