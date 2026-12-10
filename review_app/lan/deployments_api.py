"""Project-scoped deployment inventory endpoints for the browser workspace."""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Callable

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from review_app.app.translations import TRANSLATIONS
from review_app.backend.deployment_review import (
    compare_folder_paths,
    rank_folder_deployments,
    summarize_folder_preview,
)
from review_app.backend.deployments import DeploymentInputError
from review_app.backend.path_matching import normalize_path_str
from review_app.backend.provider.local_data_provider import LocalDataProvider
from review_app.lan.access import AccessPolicy
from review_app.lan.thumbnails import deployment_thumbnail_url


class FolderAssignment(BaseModel):
    target_id: str | None
    video_ids: list[str] = []


class FolderAssignmentApply(FolderAssignment):
    fingerprint: str


class FolderAvailability(BaseModel):
    note: str | None


def _folder_path(video):
    path = video["folder"]
    return (
        path
        if path is not None
        else PurePosixPath(normalize_path_str(video["video_path"])).parent.as_posix()
    )


def _clip(video):
    return {
        "id": video["video_id"],
        "name": video["filename"],
        "reference": video.get("reference", False),
        "missing": video["missing"],
    }


def build_deployments_router(
    get_provider: Callable[[], LocalDataProvider], *, shared: bool
) -> APIRouter:
    router = APIRouter(prefix="/api/deployments", tags=["deployments"])
    access = AccessPolicy(shared)

    def authorize(request: Request, project_id: str, *, write: bool = False) -> bool:
        with get_provider().Session() as session:
            access.require_project(session, request, project_id, admin=write)
        return access.can_manage(request)

    @router.get("")
    def list_deployments(project_id: str, request: Request):
        provider = get_provider()
        can_manage = authorize(request, project_id)
        footage = {
            row.get("deployment_id"): row
            for row in provider.get_overview_stats(project_id).get("deployment_footage", [])
        }
        deployments = []
        for row in provider.get_project_deployments(project_id):
            stats = footage.get(row["id"], {})
            deployments.append(
                row
                | {
                    "total_videos": stats.get("total_videos") or 0,
                    "reference_videos": stats.get("reference_videos") or 0,
                    "labeled": stats.get("labeled") or 0,
                    "hours": stats.get("hours") or 0,
                    "thumbnail_url": (
                        deployment_thumbnail_url(project_id, row["id"])
                        if stats.get("sample_video_path")
                        else None
                    ),
                }
            )
        management = provider.get_deployment_management(project_id) if can_manage else {}
        return {
            "deployments": deployments,
            "can_manage": can_manage,
            "folders": management.get("folders", []),
            "links": management.get("links", []),
            "roots": management.get("roots", []),
        }

    @router.get("/{deployment_id}/folder-clips")
    def folder_clips(
        deployment_id: str,
        project_id: str,
        folder_id: str,
        request: Request,
        whole_folder: bool = False,
    ):
        authorize(request, project_id, write=True)
        provider = get_provider()
        folder, videos, ordinary = load_folder(provider, project_id, folder_id)
        # Setup's "review reference folders" action has no single deployment
        # context yet, so it requests the full folder through this sentinel.
        clips = [
            _clip(video)
            for video in videos
            if deployment_id == "_review" or video["deployment_id"] == deployment_id
        ]
        if not clips:
            raise HTTPException(404, "This folder has no clips in the selected deployment")
        if not whole_folder:
            return {"clips": clips}
        inventory = provider.get_project_deployments(project_id)
        suggestions = {
            row["id"]: [TRANSLATIONS["en"][reason] for reason in row["reasons"]]
            for row in rank_folder_deployments(
                folder | {"unmatched_references": folder["needs_reference_review"]},
                inventory,
                ordinary_deployments=ordinary,
            )
        }
        deployments = [
            {
                "id": row["id"],
                "name": " · ".join(
                    dict.fromkeys(filter(None, (row["deployment_id"], row["name"])))
                ),
                "reasons": suggestions.get(row["id"], []),
            }
            for row in inventory
        ]
        order = {identifier: index for index, identifier in enumerate(suggestions)}
        return {
            "clips": [_clip(video) for video in videos],
            "can_assign": folder["root_id"] is not None,
            "folder": folder["folder"],
            "new_comparison_candidates": folder["new_comparison_candidates"],
            "needs_reference_review": folder["needs_reference_review"],
            "ordinary_unavailable": folder["ordinary_unavailable"],
            "review_note": folder["review_note"],
            "deployments": sorted(deployments, key=lambda row: order.get(row["id"], len(order))),
        }

    def load_folder(provider, project_id, folder_id):
        management = provider.get_deployment_management(project_id)
        folder = next((row for row in management["folders"] if row["id"] == folder_id), None)
        if folder is None:
            raise HTTPException(404, "Folder not found")
        videos = [
            video
            for video in management["videos"]
            if video["root_id"] == folder["root_id"] and _folder_path(video) == folder["folder"]
        ]
        ordinary = {
            video["deployment_id"]
            for video in management["videos"]
            if not video["reference"] and video["deployment_id"]
        }
        return folder, videos, ordinary

    @router.post("/folder-review/availability")
    def set_folder_availability(
        project_id: str,
        folder_id: str,
        payload: FolderAvailability,
        request: Request,
    ):
        authorize(request, project_id, write=True)
        provider = get_provider()
        folder, _, _ = load_folder(provider, project_id, folder_id)
        if folder["root_id"] is None:
            raise HTTPException(422, "This folder is outside the registered video directories")
        try:
            provider.set_folder_ordinary_unavailable(
                project_id, folder["root_id"], folder["folder"], payload.note
            )
            refreshed, _, _ = provider.get_deployment_folder(
                project_id, folder["root_id"], folder["folder"]
            )
        except DeploymentInputError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {
            "needs_reference_review": refreshed["needs_reference_review"],
            "ordinary_unavailable": refreshed["ordinary_unavailable"],
            "review_note": refreshed["review_note"],
        }

    @router.get("/{deployment_id}/comparison-clips")
    def comparison_clips(
        deployment_id: str, project_id: str, request: Request, source_folder: str | None = None
    ):
        authorize(request, project_id, write=True)
        provider = get_provider()
        if not any(
            row["id"] == deployment_id for row in provider.get_project_deployments(project_id)
        ):
            raise HTTPException(404, "Deployment not found")
        clips = provider.get_deployment_comparison_clips(project_id, deployment_id)
        if source_folder is None:
            return {"clips": [_clip(clip) for clip in clips]}
        paths = {
            path: compare_folder_paths(source_folder, path)
            for path in dict.fromkeys(_folder_path(clip) for clip in clips)
        }
        return {
            "clips": [
                _clip(clip) | {"path_comparison": paths[_folder_path(clip)]} for clip in clips
            ]
        }

    def assignment_plan(provider, project_id, folder_id, payload):
        folder, videos, _ = load_folder(provider, project_id, folder_id)
        if folder["root_id"] is None:
            raise HTTPException(422, "This folder is outside the registered video directories")
        if not set(payload.video_ids).issubset({video["video_id"] for video in videos}):
            raise HTTPException(422, "The selected clips must belong to this folder")
        return provider.preview_deployment_assignment(
            project_id,
            payload.video_ids,
            target_id=payload.target_id,
            action="assign" if payload.video_ids else "folder",
            folder=None
            if payload.video_ids
            else {"root_id": folder["root_id"], "path": folder["folder"]},
        )

    @router.post("/folder-assignment/preview")
    def preview_assignment(
        project_id: str, folder_id: str, payload: FolderAssignment, request: Request
    ):
        authorize(request, project_id, write=True)
        try:
            preview = assignment_plan(get_provider(), project_id, folder_id, payload)
        except DeploymentInputError as exc:
            raise HTTPException(422, str(exc)) from exc
        rows = (
            [
                {
                    "name": PurePosixPath(normalize_path_str(row["path"])).name,
                    "before": row["before_label"],
                    "after": row["before_label"] if row["preserved"] else row["after_label"],
                    "blocked": row["blocked"],
                    "preserved": row["preserved"],
                }
                for row in preview["rows"]
            ]
            if payload.video_ids
            else summarize_folder_preview(preview)
        )
        return {
            "fingerprint": preview["fingerprint"],
            "changed": preview["changed"],
            "blocked": preview["blocked"],
            "unchanged": preview["unchanged"],
            "rows": [
                row | {"blocked": TRANSLATIONS["en"].get(row["blocked"], row["blocked"])}
                for row in rows
            ],
        }

    @router.post("/folder-assignment/apply")
    def apply_assignment(
        project_id: str, folder_id: str, payload: FolderAssignmentApply, request: Request
    ):
        authorize(request, project_id, write=True)
        provider = get_provider()
        try:
            preview = assignment_plan(provider, project_id, folder_id, payload)
            if preview["fingerprint"] != payload.fingerprint:
                raise HTTPException(409, "Assignment changed. Preview the folder again.")
            if preview["blocked"]:
                raise HTTPException(409, "Blocked clips must be resolved before applying.")
            return provider.apply_deployment_assignment(preview)
        except DeploymentInputError as exc:
            if exc.key == "deployment_error_stale":
                raise HTTPException(409, "Assignment changed. Preview the folder again.") from exc
            raise HTTPException(422, str(exc)) from exc

    def save(project_id: str, request: Request, values: dict, deployment_id: str | None = None):
        provider = get_provider()
        authorize(request, project_id, write=True)
        try:
            saved_id = provider.save_deployment(project_id, values, deployment_id=deployment_id)
        except DeploymentInputError as exc:
            if exc.key in {"deployment_error_target", "deployment_error_project"}:
                raise HTTPException(404, "Deployment not found") from exc
            raise HTTPException(422, str(exc)) from exc
        return {"id": saved_id}

    @router.post("")
    def create_deployment(project_id: str, request: Request, values: dict):
        return save(project_id, request, values)

    @router.patch("/{deployment_id}")
    def update_deployment(deployment_id: str, project_id: str, request: Request, values: dict):
        return save(project_id, request, values, deployment_id)

    return router
