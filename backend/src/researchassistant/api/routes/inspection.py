"""Inspection HTTP routes; application dependencies are supplied by assembly."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response

from researchassistant.api.application_services.live_sources import read_live_sources
from researchassistant.api.application_services.result_reads import read_evidence, read_result
from researchassistant.api.application_services.v3_live import StalePage, V3Page
from researchassistant.api.dependencies import ApiDependencies
from researchassistant.api.http_errors import _inspection_http_error
from researchassistant.api.inspection_contracts import V2EvidenceDisplay
from researchassistant.api.live_service import ResearchTrail
from researchassistant.api.runtime import ApiRuntime
from researchassistant.contracts.models import V2FinalResearchOutput
from researchassistant.contracts.source_leads import LiveSourcesPage, SourceLeadsPage
from researchassistant.evidence.brief_export import BriefExportFormat, export_released_brief
from researchassistant.storage.source_leads import read_source_leads


def build_router(runtime: ApiRuntime, dependencies: ApiDependencies) -> APIRouter:
    router = APIRouter()

    @router.get("/api/research/{run_id}/trail", response_model=ResearchTrail)
    def research_trail(
        run_id: UUID,
        db_path: str = Query(min_length=1),
    ) -> ResearchTrail:
        try:
            return runtime.controller.research_trail(db_path, run_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Research run not found.") from exc
        except Exception as exc:
            raise _inspection_http_error(exc) from exc

    @router.get("/api/research/{run_id}/v2-result", response_model=V2FinalResearchOutput)
    def v2_result(
        run_id: UUID,
        db_path: str = Query(min_length=1),
    ) -> V2FinalResearchOutput:
        try:
            return read_result(db_path, run_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="V2 research result not found.") from exc
        except Exception as exc:
            raise _inspection_http_error(exc) from exc

    @router.get("/api/research/{run_id}/v2-evidence", response_model=V2EvidenceDisplay)
    def v2_evidence(
        run_id: UUID,
        db_path: str = Query(min_length=1),
    ) -> V2EvidenceDisplay:
        try:
            return read_evidence(db_path, run_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="V2 evidence details not found.") from exc
        except Exception as exc:
            raise _inspection_http_error(exc) from exc

    @router.get("/api/research/{run_id}/source-leads", response_model=SourceLeadsPage)
    def source_leads(
        run_id: UUID,
        db_path: str = Query(min_length=1),
        offset: int = Query(default=0, ge=0, le=6000),
        limit: int = Query(default=50, ge=1, le=100),
    ) -> SourceLeadsPage:
        try:
            return read_source_leads(db_path, run_id, offset=offset, limit=limit)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Research run not found.") from exc
        except Exception as exc:
            raise _inspection_http_error(exc) from exc

    @router.get("/api/research/{run_id}/live-sources", response_model=LiveSourcesPage | V3Page)
    def live_sources(
        run_id: UUID,
        db_path: str = Query(min_length=1),
        known: str | None = Query(default=None, pattern=r"^([0-9]{1,19}|[0-9a-f]{64})$"),
        offset: int | None = Query(default=None, ge=0, le=1200),
        cursor: str | None = Query(default=None, pattern=r"^[A-Za-z0-9_-]{43}$"),
        scope: Literal["live", "all", "trail"] = "live",
        limit: int = Query(default=25, ge=1, le=25),
        work_id: str | None = Query(default=None, min_length=1, max_length=4096),
    ) -> LiveSourcesPage | V3Page:
        try:
            return read_live_sources(
                db_path,
                run_id,
                known=known,
                offset=offset,
                cursor=cursor,
                limit=limit,
                scope=scope,
                work_id=work_id,
            )
        except StalePage as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Research run not found.") from exc
        except Exception as exc:
            raise _inspection_http_error(exc) from exc

    @router.get(
        "/api/research/{run_id}/export",
        response_class=Response,
        responses={
            200: {
                "content": {
                    _EXPORT_MEDIA_TYPES[export_format]: {} for export_format in BriefExportFormat
                },
                "description": "A revalidated export of a released brief.",
            }
        },
    )
    def export_brief(
        run_id: UUID,
        export_format: Annotated[BriefExportFormat, Query(alias="format")],
        release_sha256: str | None = Query(default=None, pattern=r"^[a-f0-9]{64}$"),
        db_path: str = Query(min_length=1),
    ) -> Response:
        """Read-only: re-verify a released run and return a fresh export file."""
        suffix = {"markdown": ".md", "pdf": ".pdf", "docx": ".docx"}[export_format.value]
        filename = f"research-brief-{run_id}{suffix}"
        try:
            with TemporaryDirectory(prefix="researchassistant-export-") as directory:
                destination = Path(directory) / filename
                result = export_released_brief(db_path, str(run_id), destination, export_format)
                if release_sha256 and result.metadata.rendered_brief_hash != release_sha256:
                    raise ValueError("Published brief changed. Reopen the saved result.")
                payload = destination.read_bytes()
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Research run not found.") from exc
        except Exception as exc:
            raise _inspection_http_error(exc) from exc
        return Response(
            content=payload,
            media_type=_EXPORT_MEDIA_TYPES[export_format],
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    return router


_EXPORT_MEDIA_TYPES = {
    BriefExportFormat.MARKDOWN: "text/markdown; charset=utf-8",
    BriefExportFormat.PDF: "application/pdf",
    BriefExportFormat.DOCX: (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    ),
}
