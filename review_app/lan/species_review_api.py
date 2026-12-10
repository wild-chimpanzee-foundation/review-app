"""Species Review endpoints for the browser workspace."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import literal_column, select
from sqlalchemy.orm import aliased

from review_app.app.components.inat_logo import inat_logo_svg
from review_app.backend.db.models import (
    VIDEO_CAMERA_LABEL_SQL,
    LegacyAnnotatorAlias,
    Video,
)
from review_app.backend.errors import SpeciesError
from review_app.backend.path_matching import normalize_path_str
from review_app.backend.provider.annotation_repository import ReviewRevisionConflict
from review_app.backend.provider.local_data_provider import LocalDataProvider
from review_app.backend.transcoding import inspect_transcoded_cache
from review_app.backend.utils import DEFAULT_REVIEW_THRESHOLD, df_to_records
from review_app.lan.access import AccessPolicy
from review_app.lan.accounts import username_for_identity
from review_app.lan.binary_responses import video_responses
from review_app.lan.json_values import json_value
from review_app.lan.openapi import detail_response


class OpenApiModel(BaseModel):
    model_config = ConfigDict(extra="allow")


class QueueFilters(OpenApiModel):
    """Queue filters accepted by Species Review; unknown keys remain compatible."""

    search_query: str | None = None
    selected_camera: str | None = None
    selected_deployment: str | None = None
    selected_species: list[str] | None = None
    selected_possible_species: list[str] | None = None
    selected_species_group: str | None = None
    selected_possible_species_group: str | None = None
    selected_manual_blank: str | None = None
    selected_model_blank: str | None = None
    selected_model_behavior: list[str] | None = None
    selected_behavior: list[str] | None = None
    selected_annotator: list[str] | None = None
    selected_multiple_annotators: bool | None = None
    selected_tags: list[str] | None = None
    selected_annotation_status: str | None = None
    selected_is_review_later: bool | None = None
    selected_needs_review: str | None = None
    assigned_to: str | None = None
    assigned_to_me: bool | None = None
    selected_assigned_to: list[str] | None = Field(
        default=None, description="Assigned-to identity IDs to include in the queue."
    )
    selected_sort: str | None = None
    selected_sort_direction: str | None = None
    web_safe_only: bool | None = None
    blank_threshold: float = DEFAULT_REVIEW_THRESHOLD
    species_threshold: float = DEFAULT_REVIEW_THRESHOLD


class QueueRequest(BaseModel):
    project_id: str
    filters: QueueFilters = Field(default_factory=QueueFilters)


class SpeciesQueueItem(OpenApiModel):
    id: str
    name: str
    camera: str | None


class SpeciesQueueResponse(BaseModel):
    items: list[SpeciesQueueItem]
    total: int


class SpeciesCatalogItem(OpenApiModel):
    scientific_name: str
    display_name: str
    display_name_fr: str | None
    group: str
    group_fr: str
    inat_url: str | None


class SpeciesReviewCatalogResponse(OpenApiModel):
    species: list[SpeciesCatalogItem]
    species_labels: dict[str, str]
    species_labels_fr: dict[str, str]
    annotator: str | None
    auto_transcode: bool
    behaviors: list[dict[str, Any]]
    tags: list[dict[str, Any]]
    filters: dict[str, Any]
    deployments: list[dict[str, Any]]


class ManualSelection(OpenApiModel):
    id: int | None
    observation_uuid: str | None
    species: str
    tags: list[str]
    individual_tags: list[str]
    count: int | None
    start_sec: float
    end_sec: float | None
    labeled_by: str | None
    labeled_at: str | None


class ModelSuggestion(BaseModel):
    species: str
    probability: float
    count: int


class ModelPrediction(OpenApiModel):
    annotation_type: str
    model_name: str
    value_text: str | None
    value_num: float | None
    probability: float | None


class VideoDetailResponse(OpenApiModel):
    video_id: str
    video_path: str
    video_name: str
    camera_id: str | None
    duration_sec: float | None
    created_at: str | None
    latitude: float | None
    longitude: float | None
    assigned_to: str | None
    is_blank: bool | None
    review_later: int | None
    blank_labeled_by: str | None
    blank_labeled_at: str | None
    manual_selections: list[ManualSelection]
    video_tags: list[str]
    model_suggestions: list[ModelSuggestion]
    model_annotations: list[ModelPrediction]
    predicted_blank: bool
    blank_model_probability: float | None
    max_species_confidence: float | None
    blank_threshold: float
    default_behavior: str | None = None
    needs_conversion: bool
    review_revision: str = Field(
        description="Revision token required when saving in shared mode; standalone saves may omit it.",
    )


class ReviewSaveResponse(BaseModel):
    ok: bool


class ReviewLaterResponse(BaseModel):
    value: bool


class VideoTagsResponse(BaseModel):
    tags: list[str]


class ConvertResponse(BaseModel):
    ok: bool


class ReviewSave(BaseModel):
    project_id: str
    selections: list[dict[str, Any]] = Field(default_factory=list)
    is_blank: bool | None = None
    revision: str | None = Field(
        default=None,
        description="Required for saves in shared mode; optional in standalone mode.",
    )


class ReviewLaterChange(BaseModel):
    value: bool


class VideoTagChange(BaseModel):
    key: str
    present: bool


def build_species_review_router(
    get_provider: Callable[[], LocalDataProvider],
    *,
    shared: bool,
    annotator: str | None,
) -> APIRouter:
    router = APIRouter(prefix="/api/species-review", tags=["species-review"])
    access = AccessPolicy(shared)

    def identity(request: Request) -> str | None:
        account = getattr(request.state, "account", None)
        return account.name if account is not None else annotator

    def require_project(request: Request, project_id: str) -> None:
        with get_provider().Session() as session:
            access.require_project(session, request, project_id)

    def require_video(request: Request, project_id: str, video_id: str) -> dict:
        require_project(request, project_id)
        with get_provider().Session() as session:
            row = session.execute(
                select(Video.video_path, Video.transcoded_path).where(
                    Video.video_id == video_id,
                    Video.project_id == project_id,
                    Video.is_missing.is_(False),
                )
            ).first()
        if row is None:
            raise HTTPException(404, "Video not found")
        return {"video_path": row.video_path, "transcoded_path": row.transcoded_path}

    @router.get("/catalog", response_model=SpeciesReviewCatalogResponse)
    def catalog(project_id: str, request: Request):
        provider = get_provider()
        require_project(request, project_id)
        species = provider.get_species_catalog("en", project_id=project_id)
        species_fr = provider.get_species_catalog("fr", project_id=project_id)
        behavior_names_en = provider.get_behavior_display_map("en")
        behavior_names_fr = provider.get_behavior_display_map("fr")
        filters = provider.get_queue_filter_options(project_id)
        with provider.Session() as session:
            filters["annotator_values"] = [
                {"key": key, "label": username_for_identity(session, key)}
                for key in filters["annotator_values"]
            ]
            filters["assigned_to_values"] = [
                {"key": key, "label": username_for_identity(session, key)}
                for key in provider.get_assigned_annotators(project_id)
            ]
        return {
            "species": [
                {
                    "scientific_name": name,
                    "display_name": label.removesuffix(f" ({name})"),
                    "display_name_fr": (
                        species_fr.display[name].removesuffix(f" ({name})")
                        if name in species_fr.display and species_fr.display[name] != name
                        else None
                    ),
                    "group": species.groups.get(name) or "",
                    "group_fr": species_fr.groups.get(name) or "",
                    "inat_url": species.inat.get(name),
                }
                for name, label in species.display.items()
            ],
            "species_labels": species.global_display,
            "species_labels_fr": {
                name: label for name, label in species_fr.global_display.items() if label != name
            },
            "annotator": identity(request),
            "auto_transcode": str(provider.get_setting("auto_transcode", True)).lower()
            in {"true", "1", "yes", "on"},
            "behaviors": [
                {
                    "key": key,
                    "name": name,
                    "name_en": name,
                    "name_fr": (
                        behavior_names_fr.get(key) if behavior_names_fr.get(key) != key else None
                    ),
                }
                for key, name in behavior_names_en.items()
            ],
            "tags": provider.get_all_tags(),
            "filters": filters,
            "deployments": [
                {
                    "id": row["id"],
                    "name": row.get("name") or row["deployment_id"],
                    "deployment_id": row["deployment_id"],
                }
                for row in provider.get_project_deployments(project_id)
            ],
        }

    @router.post("/queue", response_model=SpeciesQueueResponse)
    def queue(payload: QueueRequest, request: Request):
        provider = get_provider()
        require_project(request, payload.project_id)
        filters = payload.filters.model_dump(exclude_unset=True)
        filters.setdefault("selected_sort", "camera")
        filters.setdefault("selected_sort_direction", "desc")
        assigned_to_me = filters.pop("assigned_to_me", False)
        selected_assignees = filters.pop("selected_assigned_to", [])
        assigned_to_ids = set(selected_assignees) if selected_assignees else None
        if assigned_to_me:
            assigned_to = identity(request)
            mine = {assigned_to} if assigned_to else set()
            if shared and assigned_to:
                with provider.Session() as session:
                    mine.update(
                        session.scalars(
                            select(LegacyAnnotatorAlias.legacy_id).where(
                                LegacyAnnotatorAlias.annotator_name == assigned_to
                            )
                        )
                    )
            if not mine:
                return {"items": [], "total": 0}
            assigned_to_ids = mine if assigned_to_ids is None else assigned_to_ids & mine
            if not assigned_to_ids:
                return {"items": [], "total": 0}
        filters.setdefault(
            "blank_threshold",
            float(provider.get_setting("blank_threshold", DEFAULT_REVIEW_THRESHOLD)),
        )
        filters.setdefault(
            "species_threshold",
            float(provider.get_setting("species_threshold", DEFAULT_REVIEW_THRESHOLD)),
        )
        try:
            ids = provider.get_video_queue(
                filters, payload.project_id, assigned_to_ids=assigned_to_ids
            )
        except SpeciesError as exc:
            raise HTTPException(422, exc.detail or "Unknown species") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if not ids:
            return {"items": [], "total": 0}
        with provider.Session() as session:
            video = aliased(Video, name="v")
            rows = session.query(
                video.video_id,
                video.video_path,
                literal_column(VIDEO_CAMERA_LABEL_SQL).label("camera"),
            ).filter(video.project_id == payload.project_id, video.video_id.in_(ids))
            by_id = {
                row.video_id: {
                    "id": row.video_id,
                    "name": Path(normalize_path_str(row.video_path)).name,
                    "camera": row.camera,
                }
                for row in rows
            }
        return {
            "items": [by_id[video_id] for video_id in ids if video_id in by_id],
            "total": len(ids),
        }

    @router.get(
        "/videos/{video_id}",
        response_model=VideoDetailResponse,
        response_model_exclude_unset=True,
    )
    def video(video_id: str, project_id: str, request: Request):
        provider = get_provider()
        require_video(request, project_id, video_id)
        blank_threshold = float(provider.get_setting("blank_threshold", DEFAULT_REVIEW_THRESHOLD))
        detail = provider.get_video_detail(
            video_id,
            blank_threshold=blank_threshold,
            species_threshold=float(
                provider.get_setting("species_threshold", DEFAULT_REVIEW_THRESHOLD)
            ),
            obj_detection_threshold=float(
                provider.get_setting("obj_detection_threshold", DEFAULT_REVIEW_THRESHOLD)
            ),
        )
        if detail is None:
            raise HTTPException(404, "Video not found")
        with provider.Session() as session:
            assigned_to = json_value(detail.get("assigned_to"))
            blank_author = json_value(detail.get("blank_labeled_by"))
            detail["assigned_to"] = (
                username_for_identity(session, str(assigned_to)) if assigned_to else None
            )
            detail["blank_labeled_by"] = (
                username_for_identity(session, str(blank_author)) if blank_author else None
            )
            for annotation in detail.get("manual_selections", []):
                author = json_value(annotation.get("labeled_by"))
                if author:
                    annotation["labeled_by"] = username_for_identity(session, str(author))
                else:
                    annotation["labeled_by"] = None
        detail["video_path"] = normalize_path_str(detail["video_path"])
        detail["video_name"] = Path(detail["video_path"]).name
        cache = inspect_transcoded_cache(detail.get("transcoded_path"), validate_contents=False)
        detail["needs_conversion"] = not cache.current and (
            cache.exists or detail.get("needs_transcode", False)
        )
        # Match the original NiceGUI species review default. Distance AI
        # annotations are stored separately and must not seed species behaviors.
        behavior_rows = provider.get_model_annotations(video_id)
        detail["model_annotations"] = df_to_records(behavior_rows, 20)
        detail["blank_threshold"] = blank_threshold
        if not behavior_rows.empty:
            behavior_rows = behavior_rows[
                (behavior_rows["annotation_type"] == "behavior")
                & behavior_rows["value_text"].notna()
                & (behavior_rows["value_text"].fillna("").str.lower() != "dummy")
            ]["value_text"]
            if not behavior_rows.empty:
                predicted = behavior_rows.mode().iloc[0]
                if predicted and predicted not in ("does_not_react", "unlabeled"):
                    detail["default_behavior"] = str(predicted)
        return json_value(detail)

    @router.get(
        "/videos/{video_id}/media",
        response_class=FileResponse,
        responses=video_responses(),
    )
    def media(video_id: str, project_id: str, request: Request):
        row = require_video(request, project_id, video_id)
        cached = row.get("transcoded_path")
        path = (
            Path(cached)
            if inspect_transcoded_cache(cached, validate_contents=False).current
            else Path(normalize_path_str(row["video_path"]))
        )
        if not path.is_file():
            raise HTTPException(404, "Video file is unavailable on this machine")
        return FileResponse(
            path, media_type="video/mp4" if path.suffix.lower() == ".mp4" else None
        )

    @router.post(
        "/videos/{video_id}",
        response_model=ReviewSaveResponse,
        responses={
            404: detail_response("Project or video not found."),
            **(
                {409: detail_response("The revision token is missing, invalid, or stale.")}
                if shared
                else {}
            ),
        },
    )
    def save(video_id: str, payload: ReviewSave, request: Request):
        provider = get_provider()
        require_video(request, payload.project_id, video_id)
        annotator_name = identity(request)
        if shared and not payload.revision:
            raise HTTPException(
                409, "This draft has no revision token. Reload the video before saving."
            )
        try:
            provider.save_species_review(
                video_id,
                payload.selections,
                payload.is_blank,
                annotator_name,
                payload.project_id,
                payload.revision if shared else None,
            )
        except ReviewRevisionConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"ok": True}

    @router.patch("/videos/{video_id}/review-later", response_model=ReviewLaterResponse)
    def review_later(video_id: str, project_id: str, payload: ReviewLaterChange, request: Request):
        require_video(request, project_id, video_id)
        provider = get_provider()
        provider.set_review_later(video_id, payload.value)
        return {"value": payload.value}

    @router.post("/videos/{video_id}/tags", response_model=VideoTagsResponse)
    def toggle_tag(video_id: str, project_id: str, payload: VideoTagChange, request: Request):
        require_video(request, project_id, video_id)
        provider = get_provider()
        try:
            provider.set_video_tag(video_id, payload.key, payload.present, identity(request))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"tags": provider.get_video_tags(video_id)}

    @router.post("/videos/{video_id}/convert", response_model=ConvertResponse)
    def convert(video_id: str, project_id: str, request: Request, _options: dict):
        if request.headers.get("content-type", "").split(";", 1)[0] != "application/json":
            raise HTTPException(415, "Send the request as JSON")
        require_video(request, project_id, video_id)
        result = get_provider().transcode_video(video_id)
        if not result.success:
            raise HTTPException(422, result.error or "Video conversion failed")
        return {"ok": True}

    @router.get(
        "/inat-logo.svg",
        response_class=Response,
        responses={
            200: {"content": {"image/svg+xml": {"schema": {"type": "string"}}}},
        },
    )
    def inat_logo():
        return Response(inat_logo_svg(20), media_type="image/svg+xml")

    return router
