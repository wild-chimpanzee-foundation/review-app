"""Project-scoped video metadata imports for the browser workspace."""

from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pyproj.exceptions import CRSError

from review_app.backend.errors import DataImportError
from review_app.backend.provider.import_service.csv_reader import read_upload_csv
from review_app.lan.access import AccessPolicy
from review_app.lan.binary_responses import ATTACHMENT_HEADER, binary_response

MAX_METADATA_CSV_BYTES = 100 * 1024 * 1024


def build_metadata_import_router(get_provider, *, shared: bool) -> APIRouter:
    router = APIRouter(prefix="/api/metadata-import", tags=["metadata-import"])
    access = AccessPolicy(shared)

    @router.get(
        "/template",
        response_class=Response,
        responses={
            200: binary_response(
                "text/csv", "Video metadata CSV template", headers=ATTACHMENT_HEADER
            )
        },
    )
    def export_template():
        return Response(
            "path,created_at,latitude,longitude\n"
            "parent_dir/video.mp4,2024-06-01T08:30:00Z,46.9481,7.4474\n",
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="metadata_template.csv"'},
        )

    @router.post("/{project_id}/{action}")
    def import_metadata(
        project_id: str,
        action: Literal["inspect", "preview", "apply"],
        request: Request,
        file: UploadFile = File(...),
        folder_col: str = Form(""),
        file_col: str = Form(""),
        datetime_col: str = Form(""),
        lat_col: str = Form(""),
        lon_col: str = Form(""),
        source_epsg: int | None = Form(None),
    ):
        provider = get_provider()
        with provider.Session() as session:
            access.require_project(session, request, project_id, admin=True)

        if (file.size or 0) > MAX_METADATA_CSV_BYTES:
            raise HTTPException(413, "Metadata CSV exceeds the 100 MiB upload limit")
        try:
            frame = read_upload_csv(file.file)
            standard = "path" in frame.columns
            if action == "inspect":
                return {"columns": list(frame.columns), "standard": standard}
            if not standard:
                if not folder_col or not file_col:
                    raise ValueError("Choose both the folder and filename columns")
                columns = (folder_col, file_col, datetime_col, lat_col, lon_col)
                if any(column and column not in frame.columns for column in columns):
                    raise ValueError("The selected columns must exist in the uploaded file")
            if action == "preview":
                if standard:
                    return provider.validate_metadata_csv(frame, project_id)
                return provider.validate_metadata_csv(frame, project_id, folder_col, file_col)

            if standard:
                result = provider.import_video_metadata_csv(frame, project_id)
            else:
                result = provider.import_video_metadata_csv(
                    frame,
                    project_id,
                    folder_col,
                    file_col,
                    datetime_col,
                    lat_col,
                    lon_col,
                    source_epsg,
                )
            return {"updated": result["updated"], "skipped": len(result["skipped"])}
        except (ValueError, CRSError, DataImportError) as exc:
            raise HTTPException(422, str(exc)) from exc

    return router
