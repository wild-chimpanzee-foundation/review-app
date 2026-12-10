"""Preview and import existing Species annotations from CSV."""

from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

from review_app.backend.errors import DataImportError
from review_app.backend.provider.import_service import BLANK_SENTINEL, IGNORE_SENTINEL
from review_app.backend.provider.import_service.csv_reader import read_upload_csv
from review_app.lan.access import AccessPolicy
from review_app.lan.accounts import username_for_identity

MAX_SPECIES_CSV_BYTES = 100 * 1024 * 1024


class SpeciesImportOptions(BaseModel):
    mode: Literal["override", "append"] = "override"
    path_col: str = ""
    folder_col: str = ""
    video_col: str = ""
    species_col: str = ""
    behavior_col: str = ""
    count_col: str = ""
    observer_col: str = ""
    timestamp_col: str = ""
    is_blank_col: str = ""
    data_type_col: str = ""
    data_type_val: str = ""
    tag_cols: list[str] = Field(default_factory=list)
    species_mappings: dict[str, str] = Field(default_factory=dict)


def build_species_import_router(get_provider, *, shared: bool) -> APIRouter:
    router = APIRouter(prefix="/api/species-import", tags=["species-import"])
    access = AccessPolicy(shared)

    @router.post("/{project_id}/{action}")
    def import_species(
        project_id: str,
        action: Literal["inspect", "preview", "apply"],
        request: Request,
        file: UploadFile = File(...),
        options: str = Form("{}"),
        lang: Literal["en", "fr"] = Form("en"),
    ):
        provider = get_provider()
        with provider.Session() as session:
            access.require_project(session, request, project_id, admin=True)

        if (file.size or 0) > MAX_SPECIES_CSV_BYTES:
            raise HTTPException(413, "Species annotation CSV exceeds the 100 MiB upload limit")

        try:
            frame = read_upload_csv(file.file)
            standard = "is_blank" in frame and ("video_path" in frame or "video_id" in frame)
            if action == "inspect":
                return {
                    "standard": standard,
                    "columns": list(frame.columns),
                    "species": provider.get_species_display_map(lang, project_id),
                    "blank": BLANK_SENTINEL,
                    "ignore": IGNORE_SENTINEL,
                }

            config = SpeciesImportOptions.model_validate_json(options)
            mappings = config.species_mappings
            if standard:
                method = (
                    provider.validate_annotations_csv
                    if action == "preview"
                    else provider.import_annotations_csv
                )
                result = method(frame, project_id, config.mode, mappings)
                return _bounded_result(_usernames_for_import_result(provider, result))

            path_columns = (
                [config.path_col]
                if config.path_col
                else [
                    config.folder_col,
                    config.video_col,
                ]
            )
            if not all([*path_columns, config.species_col]):
                raise ValueError("Choose the video path and species columns first")
            columns = [
                *path_columns,
                config.species_col,
                config.behavior_col,
                config.count_col,
                config.observer_col,
                config.timestamp_col,
                config.is_blank_col,
                config.data_type_col,
                *config.tag_cols,
            ]
            if any(column and column not in frame.columns for column in columns):
                raise ValueError("The selected columns must exist in the uploaded file")
            common = {
                "path_col": config.path_col,
                "folder_col": config.folder_col,
                "video_col": config.video_col,
                "species_col": config.species_col,
                "data_type_col": config.data_type_col,
                "data_type_val": config.data_type_val,
                "species_mappings": mappings,
                "is_blank_col": config.is_blank_col,
                "tag_cols": config.tag_cols,
            }
            if action == "preview":
                result = provider.validate_historic_csv(frame, project_id, **common)
                if config.data_type_col:
                    values = frame[config.data_type_col].dropna().astype(str).str.strip()
                    result["data_type_values"] = sorted(set(values) - {""})[:500]
            else:
                result = provider.import_historic_csv(
                    frame,
                    project_id,
                    **common,
                    behavior_col=config.behavior_col,
                    count_col=config.count_col,
                    observer_col=config.observer_col,
                    timestamp_col=config.timestamp_col,
                    mode=config.mode,
                )
            return _bounded_result(_usernames_for_import_result(provider, result))
        except (ValueError, DataImportError) as exc:
            raise HTTPException(422, str(exc)) from exc

    return router


def _usernames_for_import_result(provider, result: dict) -> dict:
    counts = result.get("by_annotator")
    if not isinstance(counts, dict):
        return result
    with provider.Session() as session:
        result["by_annotator"] = {
            username_for_identity(session, identity): count
            for identity, count in counts.items()
            if identity
        }
    return result


def _bounded_result(result: dict) -> dict:
    if isinstance(result.get("skipped_observations"), list):
        result["skipped_observations"] = len(result["skipped_observations"])
    for key in ("skipped", "unmatched_paths", "ambiguous_paths"):
        if key in result:
            result[f"{key}_count"] = len(result[key])
            result[key] = result[key][:50]
    return result
