"""Account-based standalone and shared browser interfaces for review workflows."""

import hashlib
import json
import time
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import Lifespan

from review_app.backend.db.models import (
    Annotator,
    AnnotatorProjectAccess,
    Behavior,
    DistanceReviewTask,
    LegacyAnnotatorAlias,
    Project,
    Species,
    Tag,
    Video,
)
from review_app.backend.distance_timing import review_sample_seek_offset, sample_camera_time
from review_app.backend.path_matching import normalize_path_str
from review_app.backend.provider.distance_identities import list_distance_individuals
from review_app.backend.provider.distance_references import (
    distance_task_query,
    get_distance_reference_videos,
    list_reference_frames,
)
from review_app.backend.provider.distance_review import get_review_state
from review_app.backend.provider.distance_tasks import ensure_tasks
from review_app.backend.provider.video import _probe_frame_rate
from review_app.backend.transcoding import inspect_transcoded_cache
from review_app.backend.utils import sqlite_values
from review_app.lan.access import AccessPolicy, AuthenticatedAccount
from review_app.lan.accounts import (
    account_projects,
    authenticate,
    create_session,
    map_legacy_identity,
    provision_legacy_local_accounts,
    register_account,
    revoke_account_sessions,
    revoke_session,
    session_account,
    set_account_password,
)
from review_app.lan.binary_responses import binary_response, video_responses
from review_app.lan.deployments_api import build_deployments_router
from review_app.lan.distance_ai_import_api import build_distance_ai_import_router
from review_app.lan.distance_schemas import (
    CatalogResponse,
    ConversionResult,
    DistanceTaskDetail,
    MediaInfo,
    TargetSpecies,
    TaskSummary,
)
from review_app.lan.edits import TaskEdit, apply_edit
from review_app.lan.metadata_import_api import build_metadata_import_router
from review_app.lan.model_import_api import build_model_import_router
from review_app.lan.openapi import describe_api_middleware, detail_response
from review_app.lan.overview_api import build_overview_router
from review_app.lan.project_setup_api import build_project_setup_router
from review_app.lan.settings_api import build_settings_router
from review_app.lan.species_import_api import build_species_import_router
from review_app.lan.species_review_api import build_species_review_router
from review_app.lan.species_video_export_api import build_species_video_export_router
from review_app.lan.thumbnails import video_thumbnail

SESSION_COOKIE = "review_session"
PUBLIC_API_PATHS = frozenset(
    {
        "/api/auth/login",
        "/api/auth/register",
        "/api/auth/logout",
        "/api/auth/mode",
        "/api/auth/accounts",
    }
)


class LoginRequest(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=1024)


class RegistrationRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=120)
    password: str | None = Field(default=None, min_length=4, max_length=1024)


class PasswordResetRequest(BaseModel):
    password: str = Field(min_length=4, max_length=1024)


class LegacyMappingRequest(BaseModel):
    legacy_id: str
    account_id: str


class ProjectAccessRequest(BaseModel):
    project_ids: list[str] = Field(default_factory=list)


def sqlite_datetime(value: datetime) -> str:
    # SQLite returns these UTC datetimes without tzinfo after a reload.
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value.isoformat()


def media_path(row: dict) -> Path:
    cached = row.get("transcoded_path")
    if inspect_transcoded_cache(cached, validate_contents=False).current:
        return Path(cached)
    return Path(normalize_path_str(row["video_path"]))


@lru_cache(maxsize=256)
def frame_rate(path: Path, mtime_ns: int) -> float | None:
    return _probe_frame_rate(path, timeout_sec=4)


def playback_rate(path: Path) -> float | None:
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        return None
    return frame_rate(path, mtime)


def available_tasks(session, task_ids, project_id, *, ensure: bool = True):
    if task_ids is None:
        query = distance_task_query(session, project_id, ensure=ensure)
    else:
        query = (
            session.query(Video, DistanceReviewTask)
            .join(DistanceReviewTask, DistanceReviewTask.video_id == Video.video_id)
            .filter(DistanceReviewTask.id.in_(sqlite_values(task_ids)))
        )
        if project_id:
            query = query.filter(Video.project_id == project_id)
    return query.filter(Video.is_missing.is_(False), Video.deployment_id.is_not(None))


def task_summary(video, task, species):
    return {
        "id": task.id,
        "name": Path(normalize_path_str(video.video_path)).name,
        "camera": video.camera_id,
        "species_id": task.species_id,
        "species": species.name_en or species.scientific_name,
        "species_fr": species.name_fr,
        "scientific_name": species.scientific_name,
        "status": (
            "completed"
            if task.completed_at
            else "in_progress"
            if task.verified_at
            else "not_started"
        ),
    }


def create_app(
    provider,
    task_ids: set[str] | None,
    annotator: str | None,
    frontend: Path,
    *,
    shared: bool = False,
    lifespan: Lifespan[FastAPI] | None = None,
) -> FastAPI:
    if not shared:
        with provider.Session.begin() as session:
            provision_legacy_local_accounts(session)
    app = FastAPI(title="Distance Review", lifespan=lifespan)

    @app.get("/health", include_in_schema=False)
    def health():
        return {"status": "ok"}

    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=["*"] if shared else ["127.0.0.1", "localhost"],
    )
    access = AccessPolicy(shared)
    failed_logins: dict[str, list[float]] = {}

    def request_is_secure(request: Request) -> bool:
        return request.url.scheme == "https"

    @app.middleware("http")
    async def authenticate_api(request: Request, call_next):
        request.state.account = None
        is_api = request.url.path.startswith("/api/")
        if is_api:
            if request.url.path not in PUBLIC_API_PATHS:
                with provider.Session.begin() as session:
                    account = session_account(
                        session,
                        request.cookies.get(SESSION_COOKIE),
                        allow_passwordless=not shared,
                    )
                    if account is None:
                        return JSONResponse({"detail": "Sign in required"}, status_code=401)
                    request.state.account = AuthenticatedAccount(
                        name=account.name,
                        username=account.username,
                        display_name=account.display_name,
                        role=account.role if shared else "local",
                    )
        if is_api and request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            origin_host = urlsplit(origin).netloc if origin else ""
            request_host = request.headers.get("host", "")
            if origin and origin_host.casefold() != request_host.casefold():
                return JSONResponse({"detail": "Cross-origin request rejected"}, status_code=403)
        return await call_next(request)

    @app.middleware("http")
    async def require_loopback(request: Request, call_next):
        if not shared and (
            request.client is None or request.client.host not in {"127.0.0.1", "::1"}
        ):
            return JSONResponse({"detail": "Loopback access required"}, status_code=403)
        return await call_next(request)

    def task_for(session, task_id, request: Request):
        task = session.get(DistanceReviewTask, task_id)
        if task is None or (task_ids is not None and task_id not in task_ids):
            raise HTTPException(404, "Distance task not found")
        video = session.get(Video, task.video_id)
        if video is None or not video.deployment_id or video.is_missing:
            raise HTTPException(404, "Task footage is unavailable")
        permitted = access.project_scope(session, request)
        if permitted is not None and video.project_id not in permitted:
            raise HTTPException(404, "Distance task not found")
        return task, video

    def snapshot(session, task, video, identity: str | None = None):
        state = get_review_state(session, task.id, identity or annotator)
        state["samples"].sort(key=lambda row: (row["offset_ms"], row["id"]))
        state["individuals"] = list_distance_individuals(
            session, task.id, refresh_completion=False
        )
        state["references"] = [
            {
                "id": row["id"],
                "name": Path(normalize_path_str(row["video_path"])).name,
                "frames": list_reference_frames(session, row["id"]),
            }
            for row in get_distance_reference_videos(session, video.video_id, discover=False)
        ]
        if state["review"] is None:
            state["offsets"] = []
        encoded = json.dumps(
            jsonable_encoder(state, custom_encoder={datetime: sqlite_datetime}),
            sort_keys=True,
        )
        state["revision"] = hashlib.sha256(encoded.encode()).hexdigest()
        state.update(task_summary(video, task, session.get(Species, task.species_id)))
        state["project_id"] = video.project_id
        state["duration"] = video.duration_sec
        state["video_created_at"] = sqlite_datetime(video.created_at) if video.created_at else None
        return state, media_path(
            {"video_path": video.video_path, "transcoded_path": video.transcoded_path}
        )

    def add_timing(state, path):
        fps = playback_rate(path)
        state["fps"] = fps
        review = state["review"]
        state["playback_offsets"] = {
            offset: review_sample_seek_offset(review, offset, fps, state["duration"])
            for offset in state["offsets"]
        }
        state["camera_times"] = {
            offset: timestamp.isoformat(sep=" ")
            for offset in state["offsets"]
            if (timestamp := sample_camera_time(review, offset)) is not None
        }
        return state

    def user_for_request(request: Request) -> AuthenticatedAccount:
        return request.state.account

    @app.post(
        "/api/auth/login",
        responses={
            401: detail_response("Username or password is incorrect."),
            429: detail_response("Too many sign-in attempts."),
        },
    )
    def login(payload: LoginRequest, request: Request, response: Response):
        peer = request.client.host if request.client else "unknown"
        cutoff = time.monotonic() - 300
        attempts = [stamp for stamp in failed_logins.get(peer, []) if stamp >= cutoff]
        if len(attempts) >= 8:
            failed_logins[peer] = attempts
            raise HTTPException(429, "Too many sign-in attempts. Try again in a few minutes.")
        with provider.Session.begin() as session:
            account = authenticate(
                session,
                payload.username,
                payload.password,
                allow_passwordless=not shared,
            )
            if account is None:
                attempts.append(time.monotonic())
                failed_logins[peer] = attempts
                raise HTTPException(401, "Username or password is incorrect")
            failed_logins.pop(peer, None)
            token = create_session(session, account)
            response.set_cookie(
                SESSION_COOKIE,
                token,
                httponly=True,
                secure=request_is_secure(request),
                samesite="lax",
                max_age=12 * 60 * 60,
                path="/",
            )
            return {
                "id": account.name,
                "username": account.username,
                "display_name": account.display_name,
                "role": account.role if shared else "local",
            }

    @app.get("/api/auth/mode")
    def auth_mode():
        return {"shared": shared}

    @app.get("/api/auth/accounts")
    def login_accounts():
        with provider.Session() as session:
            return [
                {"username": row.username, "display_name": row.display_name or row.name}
                for row in session.scalars(
                    select(Annotator)
                    .where(Annotator.username.is_not(None), Annotator.disabled.is_(False))
                    .order_by(Annotator.display_name, Annotator.username)
                )
            ]

    @app.post("/api/auth/register")
    def register(payload: RegistrationRequest, request: Request, response: Response):
        try:
            with provider.Session.begin() as session:
                account = register_account(
                    session,
                    display_name=payload.display_name,
                    password=payload.password,
                    require_password=shared,
                )
                token = create_session(session, account)
                response.set_cookie(
                    SESSION_COOKIE,
                    token,
                    httponly=True,
                    secure=request_is_secure(request),
                    samesite="lax",
                    max_age=12 * 60 * 60,
                    path="/",
                )
                return {
                    "id": account.name,
                    "username": account.username,
                    "display_name": account.display_name,
                    "role": account.role if shared else "local",
                }
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/auth/me")
    def current_user(request: Request):
        account = user_for_request(request)
        return {
            "id": account.name,
            "username": account.username,
            "display_name": account.display_name,
            "role": account.role,
        }

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response):
        with provider.Session.begin() as session:
            revoke_session(session, request.cookies.get(SESSION_COOKIE))
        response.delete_cookie(SESSION_COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/admin/accounts")
    def list_accounts(request: Request):
        access.require_shared_admin(request)
        with provider.Session() as session:
            rows = session.scalars(select(Annotator).order_by(Annotator.username)).all()
            aliases = session.scalars(select(LegacyAnnotatorAlias)).all()
            by_account: dict[str, list[str]] = {}
            for alias in aliases:
                by_account.setdefault(alias.annotator_name, []).append(alias.legacy_id)
            return [
                {
                    "id": row.name,
                    "username": row.username,
                    "display_name": row.display_name or row.name,
                    "role": row.role,
                    "disabled": row.disabled,
                    "legacy_count": len(by_account.get(row.name, [])),
                    "project_ids": sorted(account_projects(session, row)),
                }
                for row in rows
                if row.username is not None
            ]

    @app.get("/api/admin/legacy-identities")
    def list_legacy_identities(request: Request):
        access.require_shared_admin(request)
        with provider.Session() as session:
            mapped = select(LegacyAnnotatorAlias.legacy_id)
            rows = session.scalars(
                select(Annotator)
                .where(Annotator.username.is_(None), ~Annotator.name.in_(mapped))
                .order_by(Annotator.name)
            ).all()
            return [
                {
                    "legacy_id": row.name,
                    "label": (
                        row.display_name
                        if row.display_name
                        and row.display_name != row.name
                        and not row.display_name.startswith("user:")
                        else f"Imported annotator {index}"
                    ),
                }
                for index, row in enumerate(rows, start=1)
            ]

    @app.put("/api/admin/accounts/{account_id}/password")
    def reset_account_password(account_id: str, payload: PasswordResetRequest, request: Request):
        current = access.require_shared_admin(request)
        if current.name == account_id:
            raise HTTPException(400, "Use your own account password flow")
        with provider.Session.begin() as session:
            target = session.get(Annotator, account_id)
            if target is None or target.username is None or target.disabled:
                raise HTTPException(404, "Account not found")
            try:
                set_account_password(session, target, payload.password)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
        return {"ok": True}

    @app.post("/api/admin/accounts/{account_id}/promote")
    def promote_account_to_admin(account_id: str, request: Request):
        access.require_shared_admin(request)
        with provider.Session.begin() as session:
            target = session.get(Annotator, account_id)
            if target is None or target.username is None:
                raise HTTPException(404, "Account not found")
            if target.role == "admin":
                raise HTTPException(400, "Account is already an admin")
            target.role = "admin"
        return {"ok": True}

    @app.put("/api/admin/accounts/{account_id}/projects")
    def update_project_access(account_id: str, payload: ProjectAccessRequest, request: Request):
        access.require_shared_admin(request)
        with provider.Session.begin() as session:
            target = session.get(Annotator, account_id)
            if target is None or target.username is None:
                raise HTTPException(404, "Account not found")
            valid_projects = set(
                session.scalars(select(Project.id).where(Project.id.in_(set(payload.project_ids))))
            )
            requested_projects = set(payload.project_ids)
            if valid_projects != requested_projects:
                raise HTTPException(400, "One or more selected projects do not exist")
            session.query(AnnotatorProjectAccess).filter_by(annotator_name=target.name).delete()
            session.add_all(
                AnnotatorProjectAccess(annotator_name=target.name, project_id=project_id)
                for project_id in requested_projects
            )
        return {"account_id": account_id, "project_ids": sorted(requested_projects)}

    @app.post("/api/admin/legacy-mappings")
    def add_legacy_mapping(payload: LegacyMappingRequest, request: Request):
        access.require_shared_admin(request)
        try:
            with provider.Session.begin() as session:
                target = session.get(Annotator, payload.account_id)
                if target is None or target.username is None:
                    raise ValueError("Select an existing sign-in account")
                map_legacy_identity(session, payload.legacy_id, target)
                return {"username": target.username}
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/admin/accounts/{account_id}/disable")
    def disable_account(account_id: str, request: Request):
        current = access.require_shared_admin(request)
        if current.name == account_id:
            raise HTTPException(400, "You cannot disable your own account")
        with provider.Session.begin() as session:
            target = session.get(Annotator, account_id)
            if target is None or target.username is None:
                raise HTTPException(404, "Account not found")
            if (
                target.role == "admin"
                and session.scalar(
                    select(Annotator.name).where(
                        Annotator.role == "admin",
                        Annotator.disabled.is_(False),
                        Annotator.name != target.name,
                    )
                )
                is None
            ):
                raise HTTPException(400, "Cannot disable the last active admin")
            target.disabled = True
            revoke_account_sessions(session, target.name)
        return {"ok": True}

    @app.post("/api/admin/accounts/{account_id}/enable")
    def enable_account(account_id: str, request: Request):
        access.require_shared_admin(request)
        with provider.Session.begin() as session:
            target = session.get(Annotator, account_id)
            if target is None or target.username is None:
                raise HTTPException(404, "Account not found")
            target.disabled = False
        return {"ok": True}

    @app.get("/api/catalog", response_model=CatalogResponse)
    def catalog(request: Request):
        account = user_for_request(request)
        with provider.Session() as session:
            query = session.query(Project)
            permitted = access.project_scope(session, request)
            if permitted is not None:
                query = query.filter(Project.id.in_(permitted))
            if task_ids is not None:
                project_ids = (
                    session.query(Video.project_id)
                    .join(DistanceReviewTask, DistanceReviewTask.video_id == Video.video_id)
                    .filter(DistanceReviewTask.id.in_(sqlite_values(task_ids)))
                )
                query = query.filter(Project.id.in_(project_ids.statement))
            project_rows = query.order_by(Project.last_opened.desc(), Project.name).all()
            video_counts = (
                dict(
                    session.query(Video.project_id, func.count(Video.video_id))
                    .filter(Video.project_id.in_([row.id for row in project_rows]))
                    .group_by(Video.project_id)
                    .all()
                )
                if project_rows
                else {}
            )
            return {
                "annotator": account.display_name or account.username or account.name,
                "username": account.username,
                "projects": [
                    {"id": row.id, "name": row.name, "video_count": video_counts.get(row.id, 0)}
                    for row in project_rows
                ],
                "behaviors": [
                    {
                        "id": row.id,
                        "name": row.name_en,
                        "name_en": row.name_en,
                        "name_fr": row.name_fr,
                        "key": row.key,
                    }
                    for row in session.query(Behavior).order_by(Behavior.name_en)
                ],
                "tags": [
                    {
                        "id": row.id,
                        "name": row.name_en,
                        "name_en": row.name_en,
                        "name_fr": row.name_fr,
                        "eligible": row.distance_individual_eligible,
                        "video_eligible": row.video_eligible,
                        "species_individual_eligible": row.species_individual_eligible,
                        "distance_individual_eligible": row.distance_individual_eligible,
                    }
                    for row in session.query(Tag).order_by(Tag.name_en)
                ],
            }

    @app.post("/api/tasks/prepare")
    def prepare_project_tasks(request: Request, project: str):
        if task_ids is not None:
            return {"ok": True}
        with provider.Session.begin() as session:
            access.require_project(session, request, project)
            ensure_tasks(session, project)
            video_ids = session.scalars(
                select(DistanceReviewTask.video_id)
                .join(Video, Video.video_id == DistanceReviewTask.video_id)
                .where(Video.project_id == project)
                .distinct()
            ).all()
            for video_id in video_ids:
                get_distance_reference_videos(session, video_id)
        return {"ok": True}

    @app.get(
        "/api/tasks",
        response_model=list[TaskSummary],
        description=(
            "List Distance tasks. The project query parameter is required when the server "
            "is not running with a fixed task assignment."
        ),
    )
    def tasks(request: Request, project: str | None = None):
        with provider.Session.begin() as session:
            if project:
                access.require_project(session, request, project)
            permitted = access.project_scope(session, request)
            if task_ids is None and not project:
                raise HTTPException(422, "Select a project")
            query = (
                available_tasks(session, task_ids, project, ensure=False)
                .join(Species, Species.id == DistanceReviewTask.species_id)
                .add_entity(Species)
                .order_by(Video.camera_id, Video.video_path, Species.scientific_name)
            )
            if permitted is not None:
                query = query.filter(Video.project_id.in_(permitted))
            return [task_summary(video, task, species) for video, task, species in query]

    @app.get("/api/distance-target-species", response_model=list[TargetSpecies])
    def distance_target_species(request: Request, project: str, lang: str = "en"):
        with provider.Session() as session:
            access.require_project(session, request, project)
            if task_ids is not None:
                assigned_species = set(
                    session.scalars(
                        select(DistanceReviewTask.species_id)
                        .join(Video, Video.video_id == DistanceReviewTask.video_id)
                        .where(
                            DistanceReviewTask.id.in_(sqlite_values(task_ids)),
                            Video.project_id == project,
                        )
                    ).all()
                )
                options = provider.get_distance_species_options(
                    project, lang, include_species_ids=list(assigned_species)
                )
                options = {
                    species_id: label
                    for species_id, label in options.items()
                    if species_id in assigned_species
                }
            else:
                options = provider.get_distance_target_species_options(project, lang)
            return [{"id": species_id, "name": label} for species_id, label in options.items()]

    @app.post("/api/tasks/{task_id}/references/prepare")
    def prepare_task_references(task_id: str, request: Request):
        with provider.Session.begin() as session:
            _, video = task_for(session, task_id, request)
            get_distance_reference_videos(session, video.video_id)
        return {"ok": True}

    @app.get("/api/tasks/{task_id}", response_model=DistanceTaskDetail)
    def load_task(task_id: str, request: Request):
        account = user_for_request(request)
        with provider.Session.begin() as session:
            task, video = task_for(session, task_id, request)
            identity = account.name
            state, path = snapshot(session, task, video, identity)
        return add_timing(state, path)

    @app.post(
        "/api/tasks/{task_id}",
        response_model=DistanceTaskDetail,
        responses={
            404: detail_response("Distance task or footage not found."),
            409: detail_response("The task changed since this draft was loaded."),
            415: detail_response("Send the edit as JSON."),
        },
    )
    def save_task(request: Request, task_id: str, edit: TaskEdit):
        account = user_for_request(request)
        identity = account.name
        if request.headers.get("content-type", "").split(";", 1)[0] != "application/json":
            raise HTTPException(415, "Send the edit as JSON")
        try:
            with provider.Session.begin() as session:
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
                task, video = task_for(session, task_id, request)
                state, _ = snapshot(session, task, video, identity)
                if state["revision"] != edit.revision:
                    raise HTTPException(
                        409, "Task changed in another tab. Your draft is still here."
                    )
                apply_edit(provider, session, task, state, edit, identity)
                session.flush()
                state, path = snapshot(session, task, video, identity)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return add_timing(state, path)

    def media_record(task_id, media_id, request: Request):
        with provider.Session() as session:
            _, video = task_for(session, task_id, request)
            if media_id == video.video_id:
                return {
                    "source_video_id": video.video_id,
                    "video_path": video.video_path,
                    "transcoded_path": video.transcoded_path,
                }
            row = next(
                (
                    ref
                    for ref in get_distance_reference_videos(
                        session, video.video_id, discover=False
                    )
                    if ref["id"] == media_id
                ),
                None,
            )
            if row is None:
                raise HTTPException(404, "Footage not found")
            return row

    def get_path(task_id, media_id, request: Request):
        path = media_path(media_record(task_id, media_id, request))
        if not path.is_file():
            raise HTTPException(404, "Footage is unavailable on this machine")
        return path

    @app.get(
        "/api/tasks/{task_id}/media/{media_id}",
        response_class=FileResponse,
        responses=video_responses(),
    )
    def media(task_id: str, media_id: str, request: Request):
        return FileResponse(get_path(task_id, media_id, request))

    @app.get("/api/tasks/{task_id}/media/{media_id}/info", response_model=MediaInfo)
    def media_info(task_id: str, media_id: str, request: Request):
        return {"fps": playback_rate(get_path(task_id, media_id, request))}

    @app.post("/api/tasks/{task_id}/media/{media_id}/convert", response_model=ConversionResult)
    def convert(request: Request, task_id: str, media_id: str, _options: dict):
        if request.headers.get("content-type", "").split(";", 1)[0] != "application/json":
            raise HTTPException(415, "Send the request as JSON")
        row = media_record(task_id, media_id, request)
        if not row["source_video_id"] or not media_path(row).is_file():
            raise HTTPException(422, "Register this footage before converting it")
        result = provider.transcode_video(row["source_video_id"])
        if not result.success:
            raise HTTPException(422, result.error or "Video conversion failed")
        return {"fps": playback_rate(Path(result.new_path))}

    @app.get(
        "/api/tasks/{task_id}/media/{media_id}/thumbnail",
        response_class=FileResponse,
        responses={200: binary_response("image/jpeg", "JPEG thumbnail image.")},
    )
    def thumbnail(task_id: str, media_id: str, request: Request):
        path = get_path(task_id, media_id, request)
        return video_thumbnail(path, provider.db_dir / "distance-thumbnails")

    def replace_provider(new_provider):
        nonlocal provider
        provider = new_provider

    app.include_router(build_settings_router(lambda: provider, replace_provider, shared=shared))
    app.include_router(build_overview_router(lambda: provider, shared=shared))
    app.include_router(build_species_video_export_router(lambda: provider, shared=shared))
    app.include_router(build_distance_ai_import_router(lambda: provider, shared=shared))
    app.include_router(build_species_import_router(lambda: provider, shared=shared))
    app.include_router(build_metadata_import_router(lambda: provider, shared=shared))
    app.include_router(build_model_import_router(lambda: provider, shared=shared))
    app.include_router(build_project_setup_router(lambda: provider, shared=shared))
    app.include_router(build_deployments_router(lambda: provider, shared=shared))
    app.include_router(
        build_species_review_router(
            lambda: provider,
            shared=shared,
            annotator=annotator,
        )
    )

    @app.get("/overview", include_in_schema=False)
    @app.get("/distance-review", include_in_schema=False)
    @app.get("/settings", include_in_schema=False)
    @app.get("/distribution", include_in_schema=False)
    @app.get("/review", include_in_schema=False)
    @app.get("/data-assignments", include_in_schema=False)
    @app.get("/deployments", include_in_schema=False)
    @app.get("/setup", include_in_schema=False)
    def frontend_page():
        return FileResponse(Path(frontend) / "index.html")

    app.mount("/", StaticFiles(directory=frontend, html=True), name="frontend")
    describe_api_middleware(
        app, session_cookie=SESSION_COOKIE, public_paths=PUBLIC_API_PATHS, shared=shared
    )
    return app
