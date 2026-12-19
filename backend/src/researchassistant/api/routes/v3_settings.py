"""Internally composed Settings endpoints with no research dispatch."""

from fastapi import APIRouter, HTTPException
from pydantic import ValidationError

from researchassistant.api.application_services.configuration import (
    v3_configuration_check,
    v3_model_options,
)
from researchassistant.api.dependencies import ApiDependencies
from researchassistant.api.http_contracts import (
    V3ConfigurationCheckInput,
    V3ConfigurationResponse,
    V3ModelOptionsResponse,
)
from researchassistant.api.runtime import ApiRuntime
from researchassistant.platform_support.desktop_settings import (
    V3InterfaceSettings,
    V3PreferenceConflict,
    read_v3_preferences,
    update_v3_preferences,
)


def settings_router(runtime: ApiRuntime, dependencies: ApiDependencies) -> APIRouter:
    path = dependencies.v3_preferences_path
    assert path is not None
    router = APIRouter()

    @router.get("/api/preferences")
    def preferences() -> V3InterfaceSettings:
        try:
            return read_v3_preferences(path).interface
        except (OSError, ValueError, RuntimeError) as exc:
            raise HTTPException(503, "Could not read saved preferences. Retry Settings.") from exc

    @router.post("/api/preferences")
    def save_preferences(payload: V3InterfaceSettings) -> V3InterfaceSettings:
        try:
            payload.require_complete_save()
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        try:
            return update_v3_preferences(path=path, interface=payload).interface
        except V3PreferenceConflict as exc:
            raise HTTPException(409, "Settings changed elsewhere. Reload before saving.") from exc
        except ValidationError as exc:
            raise HTTPException(422, "Replace retired models before saving.") from exc
        except (OSError, ValueError, RuntimeError) as exc:
            raise HTTPException(503, "Could not save preferences. Retry Settings.") from exc

    @router.get("/api/model-options")
    def model_options() -> V3ModelOptionsResponse:
        return v3_model_options()

    @router.post("/api/configuration/check")
    def configuration_check(payload: V3ConfigurationCheckInput) -> V3ConfigurationResponse:
        return v3_configuration_check(runtime, dependencies, payload)

    return router
