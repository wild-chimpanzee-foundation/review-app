"""Project creation and setup operations for the browser workspace."""

from __future__ import annotations

import secrets
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from threading import Lock
from typing import Callable

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

from review_app.app.config import VIDEO_EXTENSIONS
from review_app.backend.annotation_package.archive import MAX_ARCHIVE_BYTES
from review_app.backend.annotation_package.detection import (
    detect_setup_package,
    inspect_legacy_package,
)
from review_app.backend.db.backup import BackupError, create_backup
from review_app.backend.deployments import (
    DeploymentFolderMatch,
    DeploymentInputError,
    DeploymentSetupPreview,
    preview_deployment_setup,
)
from review_app.backend.path_matching import normalize_path_str
from review_app.backend.provider.local_data_provider import LocalDataProvider
from review_app.backend.video_tools import check_video_tools
from review_app.lan.access import AccessPolicy
from review_app.lan.accounts import username_for_identity


class PreviewRequest(BaseModel):
    path: str = Field(min_length=1, max_length=4096)


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    path: str = Field(min_length=1, max_length=4096)
    collection_id: str | None = None
    preview: dict


class PackageRoots(BaseModel):
    package_id: str
    media_roots: dict[str, str] = Field(default_factory=dict)
    project_name: str | None = None
    local_recipient: str | None = None
    allow_missing: bool = False
    annotator_map: dict[str, str] = Field(default_factory=dict)


def build_project_setup_router(
    get_provider: Callable[[], LocalDataProvider], *, shared: bool
) -> APIRouter:
    router = APIRouter(prefix="/api/projects", tags=["projects"])
    access = AccessPolicy(shared)
    packages: dict[str, tuple[str, bytes]] = {}
    opened_assignments: dict[str, object] = {}
    opened_legacy: dict[str, str] = {}
    sync_jobs: dict[str, dict] = {}
    sync_lock = Lock()
    package_lock = Lock()
    sync_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="project-sync")

    @router.get("/setup")
    def setup_info(request: Request):
        access.require_admin(request)
        provider = get_provider()
        status = check_video_tools()
        return {
            "projects": [{"id": row.id, "name": row.name} for row in provider.list_projects()],
            "collections": provider.list_collections(),
            "video_tools": {"available": status.available, "missing": list(status.missing)},
        }

    @router.post("/preview")
    def preview(payload: PreviewRequest, request: Request):
        access.require_admin(request)
        status = check_video_tools()
        if not status.available:
            raise HTTPException(400, f"Install required video tools: {', '.join(status.missing)}")
        try:
            result = preview_deployment_setup(payload.path)
        except DeploymentInputError as exc:
            raise HTTPException(422, str(exc)) from exc
        return asdict(result)

    @router.post("")
    def create(payload: ProjectCreate, request: Request):
        access.require_admin(request)
        status = check_video_tools()
        if not status.available:
            raise HTTPException(400, f"Install required video tools: {', '.join(status.missing)}")
        provider = get_provider()
        if payload.collection_id and payload.collection_id not in {
            row["id"] for row in provider.list_collections()
        }:
            raise HTTPException(400, "Species collection not found")
        try:
            raw = payload.preview
            preview = DeploymentSetupPreview(
                root=raw["root"],
                deployments=tuple(raw["deployments"]),
                folders=tuple(DeploymentFolderMatch(**row) for row in raw["folders"]),
                footage_signature=raw["footage_signature"],
            )
            project = provider.create_project(
                payload.name.strip(), payload.path, expected_preview=preview
            )
        except DeploymentInputError as exc:
            raise HTTPException(422, str(exc)) from exc
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(400, "Invalid deployment preview") from exc
        if payload.collection_id:
            provider.set_project_collection(project.id, payload.collection_id)
        return {"id": project.id, "name": project.name}

    @router.post("/package/inspect")
    async def inspect_package(request: Request, file: UploadFile = File(...)):
        access.require_admin(request)
        raw = await file.read(MAX_ARCHIVE_BYTES + 1)
        if len(raw) > MAX_ARCHIVE_BYTES:
            raise HTTPException(413, "Package exceeds the upload limit")
        try:
            kind = detect_setup_package(raw)
            provider = get_provider()
            info = (
                provider.inspect_assignment(raw)
                if kind == "assignment"
                else inspect_legacy_package(raw)
            )
            source_annotators = provider.get_bundle_annotators(raw) if kind == "legacy" else []
            local_ids = provider.get_all_annotators()
            with provider.Session() as session:
                local_annotators = [
                    {"id": identity, "username": username_for_identity(session, identity)}
                    for identity in local_ids
                ]
                annotators = [
                    {
                        "id": identity,
                        "label": username_for_identity(session, identity)
                        if username_for_identity(session, identity) != "Unknown annotator"
                        else f"Imported annotator {index}",
                    }
                    for index, identity in enumerate(source_annotators, start=1)
                ]
                if kind == "assignment" and info.get("recipient"):
                    info["recipient"] = username_for_identity(session, info["recipient"])
        except Exception as exc:
            raise HTTPException(422, str(exc)) from exc
        package_id = secrets.token_urlsafe(24)
        packages[package_id] = (kind, raw)
        while len(packages) > 3:
            expired = next(iter(packages))
            packages.pop(expired)
            opened_assignments.pop(expired, None)
            opened_legacy.pop(expired, None)
        return {
            "package_id": package_id,
            "kind": kind,
            "info": info,
            "annotators": annotators,
            "local_annotators": local_annotators,
        }

    def package_data(package_id: str, kind: str) -> bytes:
        value = packages.get(package_id)
        if value is None or value[0] != kind:
            raise HTTPException(404, "Upload the package again")
        return value[1]

    def start_package_job(package_id: str, project_id: str, kind: str, work) -> str:
        with sync_lock:
            running = next(
                (
                    value["id"]
                    for value in sync_jobs.values()
                    if value.get("package_id") == package_id and value["status"] == "running"
                ),
                None,
            )
            if running:
                return running
            if len(sync_jobs) >= 20:
                old_id = next(
                    (key for key, value in sync_jobs.items() if value["status"] != "running"),
                    None,
                )
                if old_id:
                    sync_jobs.pop(old_id, None)
            job_id = secrets.token_urlsafe(18)
            job = {
                "id": job_id,
                "project_id": project_id,
                "package_id": package_id,
                "kind": kind,
                "status": "running",
                "current": 0,
                "total": 0,
                "filename": "",
            }
            sync_jobs[job_id] = job

        def update(current: int, total: int, filename: str) -> None:
            with sync_lock:
                job.update(current=current, total=total, filename=filename)

        def run_package() -> None:
            try:
                result = work(update)
            except Exception as exc:
                with sync_lock:
                    job.update(status="error", error=str(exc))
            else:
                with sync_lock:
                    job.update(status="complete", result=result)

        sync_executor.submit(run_package)
        return job_id

    @router.post("/package/assignment/preview")
    def preview_assignment(payload: PackageRoots, request: Request):
        access.require_admin(request)
        try:
            missing = get_provider().check_assignment_media(
                package_data(payload.package_id, "assignment"), payload.media_roots
            )
        except Exception as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"missing_roots": list(missing)}

    @router.post("/package/assignment/open")
    def open_assignment(payload: PackageRoots, request: Request):
        access.require_admin(request)
        provider = get_provider()
        data = package_data(payload.package_id, "assignment")
        try:
            with package_lock:
                opened = opened_assignments.get(payload.package_id)
                if opened is None:
                    missing = provider.check_assignment_media(data, payload.media_roots)
                    if missing and not payload.allow_missing:
                        raise HTTPException(409, {"missing_roots": list(missing)})
                    opened = provider.open_assignment(
                        data,
                        payload.project_name or "Assigned project",
                        payload.media_roots,
                        local_recipient=payload.local_recipient,
                    )
                    opened_assignments[payload.package_id] = opened
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(422, str(exc)) from exc

        def sync_assignment(progress):
            stats = provider.sync_videos(
                active_project_id=opened.project_id,
                progress_callback=progress,
            )
            packages.pop(payload.package_id, None)
            opened_assignments.pop(payload.package_id, None)
            return {
                "id": opened.project_id,
                "name": payload.project_name or "Assigned project",
                "missing_video_ids": list(opened.missing_video_ids),
                "sync": stats,
            }

        job_id = start_package_job(
            payload.package_id, opened.project_id, "assignment", sync_assignment
        )
        return {"job_id": job_id, "id": opened.project_id}

    @router.post("/package/legacy/open")
    def open_legacy(payload: PackageRoots, request: Request):
        access.require_admin(request)
        provider = get_provider()
        data = package_data(payload.package_id, "legacy")
        path = (next(iter(payload.media_roots.values()), "")).strip()
        folder = Path(path).expanduser()
        if not folder.is_dir():
            raise HTTPException(400, "Choose an existing video folder")
        try:
            has_video = any(
                candidate.is_file() and candidate.suffix.lower() in VIDEO_EXTENSIONS
                for candidate in folder.rglob("*")
            )
        except OSError as exc:
            raise HTTPException(400, f"Could not read the selected video folder: {exc}") from exc
        if not has_video:
            raise HTTPException(400, "The selected folder does not contain supported video files")
        try:
            with package_lock:
                project = (
                    provider.get_project(opened_legacy[payload.package_id])
                    if payload.package_id in opened_legacy
                    else None
                )
                if project is None:
                    project = provider.create_project(
                        payload.project_name or folder.name, str(folder)
                    )
                    opened_legacy[payload.package_id] = project.id
        except Exception as exc:
            raise HTTPException(422, str(exc)) from exc

        def sync_legacy(progress):
            stats = provider.sync_videos(
                video_dir=folder,
                active_project_id=project.id,
                progress_callback=progress,
            )
            imported = provider.import_project_bundle(
                project.id, data, payload.annotator_map or None
            )
            packages.pop(payload.package_id, None)
            opened_legacy.pop(payload.package_id, None)
            return {"id": project.id, "name": project.name, "sync": stats, "imported": imported}

        job_id = start_package_job(payload.package_id, project.id, "legacy", sync_legacy)
        return {"job_id": job_id, "id": project.id}

    @router.post("/{project_id}/activate")
    def activate_project(project_id: str, request: Request):
        provider = get_provider()
        with provider.Session() as session:
            access.require_project(session, request, project_id)
        provider.touch_project(project_id)
        return {"ok": True}

    @router.get("/package/jobs/{job_id}")
    def package_job_status(job_id: str, request: Request):
        access.require_admin(request)
        with sync_lock:
            job = sync_jobs.get(job_id)
            if job is None or not job.get("package_id"):
                raise HTTPException(404, "Package open job not found")
            return dict(job)

    @router.post("/{project_id}/sync")
    def sync(project_id: str, request: Request):
        access.require_admin(request)
        provider = get_provider()
        if provider.get_project(project_id) is None:
            raise HTTPException(404, "Project not found")
        dirs = provider.get_project_dirs(project_id)
        roots = [Path(normalize_path_str(row.path)) for row in dirs]
        if not roots or any(not root.is_dir() for root in roots):
            raise HTTPException(400, "The video folder is missing")
        if not check_video_tools().available:
            raise HTTPException(400, "FFmpeg and FFprobe are required to sync videos")
        job_id = secrets.token_urlsafe(18)
        job = {
            "id": job_id,
            "project_id": project_id,
            "status": "running",
            "current": 0,
            "total": 0,
            "filename": "",
        }
        with sync_lock:
            running = next(
                (
                    value["id"]
                    for value in sync_jobs.values()
                    if value["project_id"] == project_id and value["status"] == "running"
                ),
                None,
            )
            if running:
                return {"job_id": running}
            if len(sync_jobs) >= 20:
                old_id = next(
                    (key for key, value in sync_jobs.items() if value["status"] != "running"),
                    None,
                )
                if old_id:
                    sync_jobs.pop(old_id, None)
            sync_jobs[job_id] = job

        def update(current: int, total: int, filename: str) -> None:
            with sync_lock:
                job.update(current=current, total=total, filename=filename)

        def run_sync() -> None:
            try:
                stats = provider.sync_videos(
                    progress_callback=update,
                    active_project_id=project_id,
                )
            except Exception as exc:
                with sync_lock:
                    job.update(status="error", error=str(exc))
            else:
                with sync_lock:
                    job.update(status="complete", stats=stats)

        sync_executor.submit(run_sync)
        return {"job_id": job_id}

    @router.get("/{project_id}/sync/{job_id}")
    def sync_status(project_id: str, job_id: str, request: Request):
        access.require_admin(request)
        with sync_lock:
            job = sync_jobs.get(job_id)
            if job is None or job["project_id"] != project_id:
                raise HTTPException(404, "Video sync job not found")
            return dict(job)

    @router.delete("/{project_id}")
    def delete(project_id: str, request: Request):
        access.require_admin(request)
        provider = get_provider()
        if provider.get_project(project_id) is None:
            raise HTTPException(404, "Project not found")
        backup_warning = None
        try:
            create_backup(
                reason="delete_project",
                db_path=provider.db_path,
                backup_dir=provider.db_dir / "backups",
            )
        except BackupError as exc:
            backup_warning = exc.user_message_key
        return {
            **provider.delete_project(project_id),
            "backup_warning": backup_warning,
        }

    return router
