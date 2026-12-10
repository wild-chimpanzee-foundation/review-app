"""Model annotation CSV import API for the browser workspace."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Callable

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from review_app.backend.errors import DataImportError
from review_app.backend.provider.import_service.csv_reader import read_upload_csv
from review_app.backend.provider.local_data_provider import LocalDataProvider
from review_app.lan.access import AccessPolicy
from review_app.lan.binary_responses import ATTACHMENT_HEADER, binary_response
from review_app.lan.json_values import json_value

MAX_MODEL_CSV_BYTES = 100 * 1024 * 1024
MAX_DISPLAY_ERRORS = 250


def _error_records(frame) -> list[dict]:
    rows = frame.head(MAX_DISPLAY_ERRORS).to_dict(orient="records")
    return [{key: json_value(value) for key, value in row.items()} for row in rows]


def build_model_import_router(
    get_provider: Callable[[], LocalDataProvider], *, shared: bool
) -> APIRouter:
    router = APIRouter(prefix="/api/model-import", tags=["model-import"])
    access = AccessPolicy(shared)

    def authorize_import(provider: LocalDataProvider, request: Request, project_id: str) -> None:
        with provider.Session() as session:
            access.require_project(session, request, project_id, admin=True)

    async def read_frame(file: UploadFile):
        size = file.size
        if size is None:
            size = await run_in_threadpool(_upload_size, file.file)
        if size > MAX_MODEL_CSV_BYTES:
            raise HTTPException(413, "Model CSV exceeds the 100 MiB upload limit")
        try:
            return await run_in_threadpool(read_upload_csv, file.file)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    def _upload_size(upload):
        upload.seek(0, 2)
        size = upload.tell()
        upload.seek(0)
        return size

    def parse_mappings(raw: str) -> dict[str, str]:
        try:
            value = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise HTTPException(400, "Species mappings must be valid JSON") from exc
        if not isinstance(value, dict) or any(
            not isinstance(key, str) or not isinstance(target, str)
            for key, target in value.items()
        ):
            raise HTTPException(400, "Species mappings must map strings to strings")
        return value

    def prepare_frame(
        provider: LocalDataProvider,
        frame,
        project_id: str,
        path_column: str,
        annotation_mappings: str,
        filename_match: bool,
    ):
        if not path_column:
            return frame, None
        try:
            mappings = json.loads(annotation_mappings)
        except json.JSONDecodeError as exc:
            raise HTTPException(400, "Annotation mappings must be valid JSON") from exc
        if not isinstance(mappings, list) or any(
            not isinstance(row, dict) or any(not isinstance(value, str) for value in row.values())
            for row in mappings
        ):
            raise HTTPException(400, "Annotation mappings must be a list of string mappings")
        if path_column not in frame.columns:
            raise HTTPException(400, "The selected video path column is not in the CSV")
        columns = set(frame.columns)
        if any(
            row.get(key) and row[key] not in columns
            for row in mappings
            for key in ("value_col", "prob_col", "count_col")
        ):
            raise HTTPException(400, "An annotation mapping refers to a missing CSV column")
        normalized, stats = provider.normalize_model_csv_with_mapping(
            frame,
            path_column,
            mappings,
            project_id,
            filename_match=filename_match,
        )
        return normalized, stats

    @router.get(
        "/template",
        response_class=Response,
        responses={
            200: binary_response(
                "text/csv", "Model annotation CSV template", headers=ATTACHMENT_HEADER
            )
        },
    )
    def model_import_template(project_id: str, request: Request):
        provider = get_provider()
        authorize_import(provider, request, project_id)
        content = provider.get_csv_templates(project_id)["model_annotations"]
        filename = f"model_annotations_template_{datetime.now():%Y-%m-%d}.csv"
        return Response(
            content=content,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @router.post("/preview")
    async def preview_model_import(
        request: Request,
        project_id: str = Form(...),
        species_mappings: str = Form("{}"),
        path_column: str = Form(""),
        annotation_mappings: str = Form("[]"),
        filename_match: bool = Form(False),
        file: UploadFile = File(...),
    ):
        provider = get_provider()
        authorize_import(provider, request, project_id)
        mappings = parse_mappings(species_mappings)
        frame = await read_frame(file)
        try:

            def validate():
                normalized, match_stats = prepare_frame(
                    provider, frame, project_id, path_column, annotation_mappings, filename_match
                )
                base = provider.validate_model_csv_base(normalized, project_id)
                cleaned, errors, suggestions, unmapped = provider.apply_species_mappings(
                    base, mappings
                )
                return normalized, match_stats, base, cleaned, errors, suggestions, unmapped

            (
                frame,
                match_stats,
                base,
                cleaned,
                errors,
                suggestions,
                unmapped,
            ) = await run_in_threadpool(validate)
        except DataImportError as exc:
            raise HTTPException(400, exc.detail or str(exc)) from exc
        return {
            "total_rows": base.total_rows,
            "valid_rows": len(cleaned),
            "invalid_rows": len(errors),
            "error_rows": _error_records(errors),
            "errors_truncated": max(0, len(errors) - MAX_DISPLAY_ERRORS),
            "species_mappings": suggestions,
            "unmapped_species": [row["original"] for row in unmapped],
            "species": provider.get_species_display_map("en", project_id),
            "match_stats": match_stats,
        }

    @router.post("")
    async def import_model_annotations(
        request: Request,
        project_id: str = Form(...),
        species_mappings: str = Form("{}"),
        path_column: str = Form(""),
        annotation_mappings: str = Form("[]"),
        filename_match: bool = Form(False),
        file: UploadFile = File(...),
    ):
        provider = get_provider()
        authorize_import(provider, request, project_id)
        mappings = parse_mappings(species_mappings)
        frame = await read_frame(file)

        def import_rows():
            try:
                normalized, _ = prepare_frame(
                    provider, frame, project_id, path_column, annotation_mappings, filename_match
                )
                base = provider.validate_model_csv_base(normalized, project_id)
                cleaned, errors, _, unmapped = provider.apply_species_mappings(base, mappings)
                if cleaned.empty or unmapped:
                    raise HTTPException(
                        422, "Resolve unmapped species before importing valid rows"
                    )
                result = provider.import_model_csv(
                    cleaned_df=cleaned, active_project_id=project_id
                )
                return {**result, "invalid_rows": len(errors)}
            except DataImportError as exc:
                raise HTTPException(400, exc.detail or str(exc)) from exc

        return await run_in_threadpool(import_rows)

    return router
