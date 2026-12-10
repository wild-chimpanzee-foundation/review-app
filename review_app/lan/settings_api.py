"""Settings API for the browser review workspace."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Callable

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from review_app import __version__
from review_app.backend.db.backup import create_backup
from review_app.backend.db.models import Annotator, LegacyAnnotatorAlias, Project
from review_app.backend.path_matching import normalize_path_str
from review_app.backend.provider.local_data_provider import LocalDataProvider
from review_app.backend.utils import DEFAULT_REVIEW_THRESHOLD
from review_app.lan.access import AccessPolicy
from review_app.lan.accounts import username_for_identity
from review_app.lan.backup_api import build_backup_router
from review_app.lan.binary_responses import ATTACHMENT_HEADER, binary_response


class ProjectName(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class ProjectCollection(BaseModel):
    collection_id: str | None = None


class DirectoryPath(BaseModel):
    path: str = Field(min_length=1, max_length=4096)


class SpeciesSelection(BaseModel):
    scientific_names: list[str] = Field(default_factory=list)


class DistanceRequirements(BaseModel):
    scientific_name: str
    require_age: bool
    require_sex: bool


class CustomSpecies(BaseModel):
    scientific_name: str
    name_en: str
    name_fr: str
    group_en: str
    group_fr: str
    iucn: str | None = None


class Thresholds(BaseModel):
    blank: float = Field(ge=0, le=1)
    species: float = Field(ge=0, le=1)
    object_detection: float = Field(ge=0, le=1)


class CollectionImport(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    csv: str = Field(max_length=5_000_000)


class TagCreate(BaseModel):
    name_en: str = Field(max_length=100)
    name_fr: str | None = Field(default=None, max_length=100)
    color: str = Field(default="teal", max_length=40)
    icon: str | None = Field(default=None, max_length=40)
    video_eligible: bool = True
    species_individual_eligible: bool = False
    distance_individual_eligible: bool = False


class TagUpdate(BaseModel):
    name_en: str = Field(max_length=100)
    name_fr: str | None = Field(default=None, max_length=100)
    color: str = Field(max_length=40)
    individual_eligible: bool | None = None
    video_eligible: bool | None = None
    species_individual_eligible: bool | None = None
    distance_individual_eligible: bool | None = None


def build_settings_router(
    get_provider: Callable[[], LocalDataProvider],
    set_provider: Callable[[LocalDataProvider], None],
    *,
    shared: bool,
) -> APIRouter:
    router = APIRouter(prefix="/api/settings", tags=["settings"])
    access = AccessPolicy(shared)

    @router.get("")
    def get_settings(request: Request, project_id: str | None = None):
        provider = get_provider()
        with provider.Session() as session:
            query = session.query(Project)
            permitted = access.project_scope(session, request)
            if permitted is not None:
                query = query.filter(Project.id.in_(permitted))
            projects = [{"id": row.id, "name": row.name} for row in query.order_by(Project.name)]
            selected = None
            if project_id:
                row = access.require_project(session, request, project_id)
                selected = {"id": row.id, "name": row.name}

        expose_annotators = not shared
        annotator_counts = provider.get_annotator_annotation_counts() if expose_annotators else {}
        current_annotator = getattr(getattr(request.state, "account", None), "name", None)
        with provider.Session() as session:
            annotators = [
                {
                    "id": name,
                    "username": username_for_identity(session, name),
                    "annotation_count": annotator_counts.get(name, 0),
                    "is_current": name == current_annotator,
                }
                for name in provider.get_all_annotators()
            ]
        result = {
            "version": __version__,
            "projects": projects,
            "project": None,
            "collections": provider.list_collections(),
            "tags": provider.get_all_tags(),
            "annotators": annotators if expose_annotators else [],
            "thresholds": {
                "blank": float(provider.get_setting("blank_threshold", DEFAULT_REVIEW_THRESHOLD)),
                "species": float(
                    provider.get_setting("species_threshold", DEFAULT_REVIEW_THRESHOLD)
                ),
                "object_detection": float(
                    provider.get_setting("obj_detection_threshold", DEFAULT_REVIEW_THRESHOLD)
                ),
            },
        }
        if selected:
            dirs = provider.get_project_dirs(project_id)
            species = provider.get_species_display_map("en")
            species_fr = provider.get_species_display_map("fr")
            distance_rules = provider.get_distance_review_species(project_id)
            result["project"] = {
                "id": selected["id"],
                "name": selected["name"],
                "collection_id": provider.get_project_collection(project_id),
                "directories": [
                    {
                        "id": row.id,
                        "path": normalize_path_str(row.path),
                        "exists": Path(normalize_path_str(row.path)).is_dir(),
                    }
                    for row in dirs
                ],
                "missing_count": provider.count_missing_videos(project_id),
                "species": [
                    {
                        "scientific_name": name,
                        "display_name": label,
                        "display_name_fr": (
                            species_fr[name] if species_fr.get(name, name) != name else None
                        ),
                    }
                    for name, label in species.items()
                ],
                "project_species": provider.get_project_species(project_id),
                "distance_species": distance_rules,
            }
        return result

    @router.delete("/annotators/{name}")
    def delete_annotator(name: str, request: Request):
        if shared:
            raise HTTPException(403, "Shared accounts are managed in the account manager")
        access.require_admin(request)
        account = getattr(request.state, "account", None)
        if account is not None and account.name == name:
            raise HTTPException(400, "You cannot delete your own account")
        provider = get_provider()
        try:
            provider.remove_annotator(name)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"deleted": name}

    @router.put("/project/{project_id}/name")
    def update_project_name(project_id: str, payload: ProjectName, request: Request):
        access.require_admin(request)
        provider = get_provider()
        with provider.Session() as session:
            access.require_project(session, request, project_id)
        name = payload.name.strip()
        if not name:
            raise HTTPException(400, "Project name is required")
        try:
            provider.update_project_name(project_id, name)
        except IntegrityError as exc:
            raise HTTPException(409, "A project with that name already exists") from exc
        return {"id": project_id, "name": name}

    @router.put("/project/{project_id}/collection")
    def update_project_collection(project_id: str, payload: ProjectCollection, request: Request):
        access.require_admin(request)
        provider = get_provider()
        with provider.Session() as session:
            access.require_project(session, request, project_id)
        if payload.collection_id and payload.collection_id not in {
            row["id"] for row in provider.list_collections()
        }:
            raise HTTPException(404, "Species collection not found")
        provider.set_project_collection(project_id, payload.collection_id)
        return {"collection_id": payload.collection_id}

    @router.put("/directories/{directory_id}")
    def update_directory(directory_id: str, payload: DirectoryPath, request: Request):
        access.require_admin(request)
        path = Path(payload.path).expanduser()
        if not path.is_dir():
            raise HTTPException(400, "Folder does not exist on the server")
        provider = get_provider()
        directory = next(
            (
                row
                for project in provider.list_projects()
                for row in provider.get_project_dirs(project.id)
                if row.id == directory_id
            ),
            None,
        )
        if directory is None:
            raise HTTPException(404, "Video folder not found")
        with provider.Session() as session:
            access.require_project(session, request, directory.project_id)
        updated = provider.update_project_dir(directory_id, str(path))
        return {"id": directory_id, "path": normalize_path_str(updated.path)}

    @router.delete("/project/{project_id}/missing-videos")
    def delete_missing_videos(project_id: str, request: Request):
        access.require_admin(request)
        provider = get_provider()
        with provider.Session() as session:
            access.require_project(session, request, project_id)
        return {"deleted": provider.delete_missing_videos(project_id)}

    @router.put("/project/{project_id}/species")
    def update_project_species(project_id: str, payload: SpeciesSelection, request: Request):
        access.require_admin(request)
        provider = get_provider()
        with provider.Session() as session:
            access.require_project(session, request, project_id)
        known = set(provider.get_species_display_map("en"))
        if not set(payload.scientific_names) <= known:
            raise HTTPException(400, "Unknown species in selection")
        provider.set_project_species(project_id, payload.scientific_names)
        return {"scientific_names": sorted(payload.scientific_names)}

    @router.post("/species")
    def add_custom_species(payload: CustomSpecies, request: Request):
        access.require_admin(request)
        values = {
            "scientific name": payload.scientific_name.strip(),
            "English name": payload.name_en.strip(),
            "French name": payload.name_fr.strip(),
            "English group": payload.group_en.strip(),
            "French group": payload.group_fr.strip(),
        }
        if any(not value for value in values.values()):
            raise HTTPException(
                400,
                f"Required species fields cannot be blank: {', '.join(k for k, v in values.items() if not v)}",
            )
        provider = get_provider()
        try:
            created = provider.add_custom_species(
                values["scientific name"],
                values["English name"],
                values["French name"],
                values["English group"],
                values["French group"],
                payload.iucn.strip() if payload.iucn else None,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if not created:
            raise HTTPException(409, "Species already exists")
        return {"scientific_name": values["scientific name"]}

    @router.put("/project/{project_id}/distance-species")
    def update_distance_species(project_id: str, payload: SpeciesSelection, request: Request):
        access.require_admin(request)
        provider = get_provider()
        with provider.Session() as session:
            access.require_project(session, request, project_id)
        known = set(provider.get_species_display_map("en"))
        if not set(payload.scientific_names) <= known:
            raise HTTPException(400, "Unknown species in selection")
        provider.set_distance_review_species(project_id, payload.scientific_names)
        return provider.get_distance_review_species(project_id)

    @router.put("/project/{project_id}/distance-requirements")
    def update_distance_requirements(
        project_id: str, payload: DistanceRequirements, request: Request
    ):
        access.require_admin(request)
        provider = get_provider()
        with provider.Session() as session:
            access.require_project(session, request, project_id)
        provider.set_distance_review_requirements(
            project_id,
            payload.scientific_name,
            require_age=payload.require_age,
            require_sex=payload.require_sex,
        )
        return provider.get_distance_review_species(project_id)[payload.scientific_name]

    @router.put("/thresholds")
    def update_thresholds(payload: Thresholds, request: Request):
        access.require_admin(request)
        provider = get_provider()
        provider.set_setting("blank_threshold", payload.blank)
        provider.set_setting("species_threshold", payload.species)
        provider.set_setting("obj_detection_threshold", payload.object_detection)
        return payload.model_dump()

    @router.post("/collections/import")
    def import_collection(payload: CollectionImport, request: Request):
        access.require_admin(request)
        provider = get_provider()
        try:
            count = provider.import_collection_from_csv(payload.name.strip(), payload.csv)
        except Exception as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"name": payload.name.strip(), "species_count": count}

    @router.post("/tags")
    def add_tag(payload: TagCreate, request: Request):
        access.require_admin(request)
        provider = get_provider()
        try:
            tag = provider.create_custom_tag(
                payload.name_en,
                payload.color,
                payload.name_fr,
                icon=payload.icon,
                video_eligible=payload.video_eligible,
                species_individual_eligible=payload.species_individual_eligible,
                distance_individual_eligible=payload.distance_individual_eligible,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return tag

    @router.put("/tags/{tag_key}")
    def update_tag(tag_key: str, payload: TagUpdate, request: Request):
        access.require_admin(request)
        provider = get_provider()
        try:
            provider.update_tag_names(tag_key, payload.name_en, payload.name_fr)
            provider.update_tag_color(tag_key, payload.color)
            if (
                payload.video_eligible is not None
                or payload.species_individual_eligible is not None
                or payload.distance_individual_eligible is not None
            ):
                current = next(
                    (row for row in provider.get_all_tags() if row["key"] == tag_key), None
                )
                if current is None:
                    raise ValueError("Custom tag not found")
                provider.set_tag_scopes(
                    tag_key,
                    video_eligible=(
                        payload.video_eligible
                        if payload.video_eligible is not None
                        else current["video_eligible"]
                    ),
                    species_individual_eligible=(
                        payload.species_individual_eligible
                        if payload.species_individual_eligible is not None
                        else current["species_individual_eligible"]
                    ),
                    distance_individual_eligible=(
                        payload.distance_individual_eligible
                        if payload.distance_individual_eligible is not None
                        else current["distance_individual_eligible"]
                    ),
                )
            elif payload.individual_eligible is not None:
                provider.set_tag_individual_eligibility(tag_key, payload.individual_eligible)
            else:
                raise ValueError("At least one tag scope must be provided")
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return next((row for row in provider.get_all_tags() if row["key"] == tag_key), None)

    @router.delete("/tags/{tag_key}")
    def delete_tag(tag_key: str, request: Request):
        access.require_admin(request)
        provider = get_provider()
        try:
            provider.delete_custom_tag(tag_key)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"deleted": tag_key}

    @router.post("/project/{project_id}/delete-model-annotations")
    def delete_model_annotations(project_id: str, request: Request):
        access.require_admin(request)
        provider = get_provider()
        with provider.Session() as session:
            access.require_project(session, request, project_id)
        return {"deleted": provider.delete_model_annotations(project_id)}

    @router.post("/project/{project_id}/delete-distance-ai")
    def delete_distance_ai(project_id: str, request: Request):
        access.require_admin(request)
        provider = get_provider()
        with provider.Session() as session:
            access.require_project(session, request, project_id)
        provider.delete_distance_ai_annotations(project_id)
        return {"ok": True}

    @router.post(
        "/backup",
        response_class=Response,
        responses={
            200: binary_response(
                "application/octet-stream", "SQLite database backup", headers=ATTACHMENT_HEADER
            )
        },
    )
    def backup(request: Request):
        access.require_admin(request)
        provider = get_provider()
        try:
            path = create_backup(
                reason="manual",
                db_path=provider.db_path,
                backup_dir=provider.db_dir / "backups",
            )
        except Exception as exc:
            raise HTTPException(500, f"Backup failed: {exc}") from exc
        return FileResponse(path, filename=path.name, media_type="application/octet-stream")

    def restore_backup(path: Path) -> None:
        provider = get_provider()
        set_provider(provider.restore_from_backup(path))

    router.include_router(
        build_backup_router(
            lambda: get_provider().db_dir / "backups",
            restore_backup,
            access.require_admin,
        ),
    )

    @router.post("/reset")
    def reset_database(request: Request):
        access.require_admin(request)
        provider = get_provider()
        try:
            create_backup(
                reason="reset_database",
                db_path=provider.db_path,
                backup_dir=provider.db_dir / "backups",
            )
            with tempfile.TemporaryDirectory(prefix="review-empty-db-") as temp_dir:
                empty_provider = LocalDataProvider(data_dir=Path(temp_dir))
                with provider.Session() as source, empty_provider.Session() as target:
                    annotators = source.scalars(select(Annotator)).all()
                    aliases = source.scalars(select(LegacyAnnotatorAlias)).all()
                    target.add_all(
                        [
                            Annotator(
                                name=row.name,
                                display_name=row.display_name,
                                username=row.username,
                                password_hash=row.password_hash,
                                role=row.role,
                                disabled=row.disabled,
                                created_at=row.created_at,
                            )
                            for row in annotators
                        ]
                    )
                    target.add_all(
                        [
                            LegacyAnnotatorAlias(
                                legacy_id=row.legacy_id,
                                annotator_name=row.annotator_name,
                            )
                            for row in aliases
                        ]
                    )
                    target.commit()
                empty_path = empty_provider.db_path
                empty_provider.engine.dispose()
                set_provider(provider.restore_from_backup(empty_path))
        except Exception as exc:
            raise HTTPException(500, f"Database reset failed: {exc}") from exc
        return {"ok": True, "signed_out": True}

    @router.get(
        "/log",
        response_class=Response,
        responses={
            200: binary_response("text/plain", "Application log file", headers=ATTACHMENT_HEADER)
        },
    )
    def download_log(request: Request):
        access.require_admin(request)
        path = get_provider().db_dir / "app.log"
        if not path.is_file():
            raise HTTPException(404, "Log file is not available")
        return FileResponse(path, filename="app.log", media_type="text/plain")

    return router
