"""Browser access to the project-scoped Distance AI package importer."""

from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile

from review_app.backend.distance_ai_package import MAX_ZIP_BYTES
from review_app.backend.provider.import_service._distance_ai import StaleReferenceOverwriteError
from review_app.lan.access import AccessPolicy

PREDICTION_COLUMNS = (
    "prediction_id",
    "individual_id",
    "time_s",
    "predicted_distance_m",
    "suggested_reference_id",
    "mask_path",
)


def build_distance_ai_import_router(get_provider, *, shared: bool) -> APIRouter:
    router = APIRouter(prefix="/api/distance-ai-import", tags=["distance-ai-import"])
    access = AccessPolicy(shared)

    def require_project(request, project_id):
        provider = get_provider()
        with provider.Session() as session:
            access.require_project(session, request, project_id, admin=True)
        return provider

    @router.get("/{project_id}/runs")
    def list_runs(project_id: str, request: Request):
        return require_project(request, project_id).list_distance_imports(project_id)

    @router.get("/{project_id}/runs/{import_id}")
    def inspect_run(project_id: str, import_id: str, request: Request):
        provider = require_project(request, project_id)
        try:
            run = provider.get_distance_import(project_id, import_id)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc
        return {
            "references": len(run["references"]),
            "individuals": len(run["individuals"]),
            "predictions": len(run["predictions"]),
            "rows": [
                {column: row.get(column) for column in PREDICTION_COLUMNS}
                for row in run["predictions"][:100]
            ],
        }

    @router.post("/{project_id}/{action}")
    def upload_package(
        project_id: str,
        action: Literal["preview", "accept-species", "apply"],
        request: Request,
        file: UploadFile = File(...),
        prepare_species: bool = Form(False),
        replace_video_ids: list[str] = Form(default=[]),
        reference_overwrite_token: str | None = Form(None),
    ):
        provider = require_project(request, project_id)
        if file.size is not None and file.size > MAX_ZIP_BYTES:
            raise HTTPException(413, "AI Distance ZIP must be at most 32 MiB")
        data = file.file.read(MAX_ZIP_BYTES + 1)
        if len(data) > MAX_ZIP_BYTES:
            raise HTTPException(413, "AI Distance ZIP must be at most 32 MiB")
        try:
            if action == "apply":
                result = provider.import_distance_ai_package(
                    project_id,
                    data,
                    prepare_species=prepare_species,
                    replace_video_ids=replace_video_ids,
                    reference_overwrite_token=reference_overwrite_token,
                )
                return {"import_id": result["import_id"]}
            if action == "accept-species":
                provider.add_distance_ai_species_annotations(project_id, data)
            return provider.preview_distance_ai_package(project_id, data)
        except StaleReferenceOverwriteError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    return router
