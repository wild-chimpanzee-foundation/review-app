"""Browser download API for manually annotated Species footage."""

from __future__ import annotations

import json
import tempfile
import zipfile
from pathlib import Path
from typing import Callable

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from review_app.backend.path_matching import normalize_path_str
from review_app.backend.provider.assignment_service import safe_species_export_folder
from review_app.backend.provider.local_data_provider import LocalDataProvider
from review_app.lan.access import AccessPolicy
from review_app.lan.binary_responses import ATTACHMENT_HEADER, binary_response


class SpeciesVideoExportRequest(BaseModel):
    species_names: list[str] = Field(min_length=1)


def build_species_video_export_router(
    get_provider: Callable[[], LocalDataProvider], *, shared: bool
) -> APIRouter:
    router = APIRouter(prefix="/api/overview", tags=["species-video-export"])
    access = AccessPolicy(shared)

    def authorize(provider: LocalDataProvider, project_id: str, request: Request) -> None:
        with provider.Session() as session:
            access.require_project(session, request, project_id, admin=True)

    @router.get("/{project_id}/species-video-export/options")
    def options(project_id: str, request: Request, lang: str = "en"):
        provider = get_provider()
        authorize(provider, project_id, request)
        species = provider.get_queue_filter_options(project_id)["species_values"]
        display = provider.get_species_display_map(lang=lang, project_id=project_id)
        return {
            "species": [
                {
                    "scientific_name": name,
                    "display_name": display.get(name, name),
                    "folder_name": safe_species_export_folder(
                        display.get(name, name).removesuffix(f" ({name})")
                    ),
                }
                for name in sorted(species, key=lambda value: display.get(value, value))
            ]
        }

    @router.post(
        "/{project_id}/species-video-export",
        response_class=Response,
        responses={
            200: binary_response(
                "application/zip",
                "Species footage ZIP archive",
                headers=ATTACHMENT_HEADER
                | {
                    "X-Copied-Count": "Number of footage files included in the archive.",
                    "X-Missing-Count": "Number of matching footage files unavailable.",
                },
            )
        },
    )
    def export(
        project_id: str, body: SpeciesVideoExportRequest, request: Request, lang: str = "en"
    ):
        provider = get_provider()
        authorize(provider, project_id, request)
        selected = list(dict.fromkeys(body.species_names))
        available = set(provider.get_queue_filter_options(project_id)["species_values"])
        if not selected or any(name not in available for name in selected):
            raise HTTPException(422, "Select annotated species from this project.")
        try:
            _selected, project_roots, rows = provider.get_species_video_export_sources(
                project_id, selected, include_missing=True
            )
        except RuntimeError as exc:
            raise HTTPException(422, str(exc)) from exc
        roots = [root.resolve() for root in project_roots]
        if not rows:
            raise HTTPException(422, "No manually annotated videos match the selected species.")

        display = provider.get_species_display_map(lang=lang, project_id=project_id)
        missing = 0
        entries: dict[str, Path] = {}
        for species_name, _video_id, raw_path, unavailable in rows:
            source = Path(normalize_path_str(raw_path))
            if unavailable or not source.is_file():
                missing += 1
                continue
            resolved = source.resolve()
            if not any(resolved.is_relative_to(root) for root in roots):
                raise HTTPException(422, "A video path is outside the registered project roots.")
            root = next(
                (root for root in project_roots if source.is_relative_to(root)),
                None,
            )
            if root is None:
                raise HTTPException(422, "A video path is outside the registered project roots.")
            relative = source.relative_to(root)
            if ".." in relative.parts:
                raise HTTPException(422, "A video path is outside the registered project roots.")
            label = safe_species_export_folder(
                display.get(species_name, species_name).removesuffix(f" ({species_name})")
            )
            name = f"{label}/{relative.as_posix()}"
            if name in entries and entries[name] != resolved:
                raise HTTPException(
                    422, "Two videos would have the same location in the export ZIP."
                )
            entries[name] = resolved
        if not entries:
            raise HTTPException(422, f"All {missing} matching video files are unavailable.")

        temp = tempfile.NamedTemporaryFile(prefix="species-footage-", suffix=".zip", delete=False)
        temp.close()
        try:
            with zipfile.ZipFile(
                temp.name, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True
            ) as archive:
                for archive_name, source in entries.items():
                    archive.write(source, archive_name)
                archive.writestr(
                    "manifest.json",
                    json.dumps(
                        {
                            "copied_count": len(entries),
                            "missing_count": missing,
                            "files": list(entries),
                        },
                        indent=2,
                    ),
                )
        except Exception:
            Path(temp.name).unlink(missing_ok=True)
            raise
        return FileResponse(
            temp.name,
            media_type="application/zip",
            filename="species-footage.zip",
            background=BackgroundTask(Path(temp.name).unlink, missing_ok=True),
            headers={"X-Copied-Count": str(len(entries)), "X-Missing-Count": str(missing)},
        )

    return router
