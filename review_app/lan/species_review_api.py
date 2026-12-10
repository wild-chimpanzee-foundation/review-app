"""Species Review endpoints for the browser workspace."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import literal_column, select
from sqlalchemy.orm import aliased

from review_app.app.components.inat_logo import inat_logo_svg
from review_app.backend.db.models import (
    VIDEO_CAMERA_LABEL_SQL,
    LegacyAnnotatorAlias,
    Video,
    VideoLabel,
)
from review_app.backend.errors import SpeciesError
from review_app.backend.path_matching import normalize_path_str
from review_app.backend.provider.local_data_provider import LocalDataProvider
from review_app.backend.transcoding import inspect_transcoded_cache
from review_app.backend.utils import DEFAULT_REVIEW_THRESHOLD, df_to_records
from review_app.lan.access import AccessPolicy
from review_app.lan.accounts import username_for_identity
from review_app.lan.json_values import json_value


class QueueRequest(BaseModel):
    project_id: str
    filters: dict[str, Any] = Field(default_factory=dict)


class ReviewSave(BaseModel):
    project_id: str
    selections: list[dict[str, Any]] = Field(default_factory=list)
    is_blank: bool | None = None
    video_tags: list[str] | None = None
    review_later: bool | None = None
    revision: str | None = None


class ReviewLaterChange(BaseModel):
    value: bool


class VideoTagChange(BaseModel):
    key: str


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

    @router.get("/catalog")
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

    @router.post("/queue")
    def queue(payload: QueueRequest, request: Request):
        provider = get_provider()
        require_project(request, payload.project_id)
        filters = dict(payload.filters)
        filters.setdefault("selected_sort", "camera")
        filters.setdefault("selected_sort_direction", "desc")
        assigned_to_me = filters.pop("assigned_to_me", False)
        assigned_to_ids = None
        if assigned_to_me:
            filters.pop("assigned_to", None)
            assigned_to = identity(request)
            assigned_to_ids = {assigned_to} if assigned_to else set()
            if shared and assigned_to:
                with provider.Session() as session:
                    assigned_to_ids.update(
                        session.scalars(
                            select(LegacyAnnotatorAlias.legacy_id).where(
                                LegacyAnnotatorAlias.annotator_name == assigned_to
                            )
                        )
                    )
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

    @router.get("/videos/{video_id}")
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

    @router.get("/videos/{video_id}/media")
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

    @router.post("/videos/{video_id}")
    def save(video_id: str, payload: ReviewSave, request: Request):
        provider = get_provider()
        require_video(request, payload.project_id, video_id)
        annotator_name = identity(request)
        if shared and not payload.revision:
            raise HTTPException(
                409, "This draft has no revision token. Reload the video before saving."
            )
        selections = [{**row, "labeled_by": annotator_name} for row in payload.selections]
        try:
            if shared:
                # BEGIN IMMEDIATE makes validation and the save one atomic write.
                with provider.engine.connect() as conn:
                    conn.exec_driver_sql("BEGIN IMMEDIATE")
                    current = provider._current_review_revision(conn, video_id)
                    try:
                        supplied = json.loads(payload.revision or "")
                        current_parts = json.loads(current)
                        valid = (
                            isinstance(supplied, dict)
                            and supplied.get("annotations") == current_parts["annotations"]
                        )
                        if payload.review_later is not None:
                            valid = (
                                valid
                                and supplied.get("review_later") == current_parts["review_later"]
                            )
                        if payload.video_tags is not None:
                            valid = (
                                valid and supplied.get("video_tags") == current_parts["video_tags"]
                            )
                    except (TypeError, ValueError, UnicodeError):
                        valid = False
                    if not valid:
                        conn.rollback()
                        raise HTTPException(
                            409,
                            "This video changed since you loaded it. Your draft is still here; reload the video to review the latest annotations.",
                        )
                    current_review_later = conn.execute(
                        select(VideoLabel.review_later).where(VideoLabel.video_id == video_id)
                    ).scalar_one_or_none()
                    provider._apply_manual_reviews(
                        conn,
                        [
                            {
                                "video_id": video_id,
                                "selections": selections,
                                "is_blank": payload.is_blank,
                                "labeled_by": annotator_name,
                            }
                        ],
                        payload.project_id,
                        False,
                        {
                            video_id: payload.review_later
                            if payload.review_later is not None
                            else bool(current_review_later)
                        },
                        {},
                        {video_id: payload.video_tags} if payload.video_tags is not None else {},
                    )
                    conn.commit()
            else:
                provider.apply_manual_reviews(
                    [
                        {
                            "video_id": video_id,
                            "selections": selections,
                            "is_blank": payload.is_blank,
                            "labeled_by": annotator_name,
                        }
                    ],
                    active_project_id=payload.project_id,
                    review_later={video_id: payload.review_later}
                    if payload.review_later is not None
                    else None,
                    video_tags={video_id: payload.video_tags}
                    if payload.video_tags is not None
                    else None,
                )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"ok": True}

    @router.patch("/videos/{video_id}/review-later")
    def review_later(video_id: str, project_id: str, payload: ReviewLaterChange, request: Request):
        require_video(request, project_id, video_id)
        provider = get_provider()
        provider.set_review_later(video_id, payload.value)
        return {"value": payload.value}

    @router.post("/videos/{video_id}/tags")
    def toggle_tag(video_id: str, project_id: str, payload: VideoTagChange, request: Request):
        require_video(request, project_id, video_id)
        provider = get_provider()
        try:
            provider.toggle_video_tag(video_id, payload.key, identity(request))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"tags": provider.get_video_tags(video_id)}

    @router.post("/videos/{video_id}/convert")
    def convert(video_id: str, project_id: str, request: Request, _options: dict):
        if request.headers.get("content-type", "").split(";", 1)[0] != "application/json":
            raise HTTPException(415, "Send the request as JSON")
        require_video(request, project_id, video_id)
        result = get_provider().transcode_video(video_id)
        if not result.success:
            raise HTTPException(422, result.error or "Video conversion failed")
        return {"ok": True}

    @router.get("/inat-logo.svg")
    def inat_logo():
        return Response(inat_logo_svg(20), media_type="image/svg+xml")

    return router
