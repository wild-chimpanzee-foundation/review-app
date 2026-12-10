"""Project-scoped summary data for the browser overview page."""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from review_app.backend.annotation_package.naming import package_stem
from review_app.backend.annotation_package.scope import AssignmentRequest
from review_app.backend.db.models import Annotator, AnnotatorProjectAccess, Species
from review_app.backend.path_matching import normalize_path_str
from review_app.backend.provider.local_data_provider import LocalDataProvider
from review_app.lan.access import AccessPolicy
from review_app.lan.accounts import register_account, username_for_identity
from review_app.lan.binary_responses import ATTACHMENT_HEADER, binary_response
from review_app.lan.json_values import json_value
from review_app.lan.thumbnails import deployment_thumbnail_url, video_thumbnail

logger = logging.getLogger(__name__)


class DistanceExportSelection(BaseModel):
    task_ids: list[str] = Field(min_length=1)


class AssignmentRecipientSelection(BaseModel):
    recipients: list[str] = Field(min_length=1)


class AssignmentDistanceSelection(BaseModel):
    target_species: str
    start_time: str | None = None
    end_time: str | None = None


class AssignmentPrepareRequest(BaseModel):
    stage: str
    recipient: str
    video_ids: list[str] = Field(min_length=1)
    target_species: str | None = None
    start_time: str | None = None
    end_time: str | None = None


class AssignmentPrepareBatch(BaseModel):
    requests: list[AssignmentPrepareRequest] = Field(min_length=1)
    clear_video_ids: list[str] = Field(default_factory=list)


class AssignmentPackages(BaseModel):
    assignment_ids: list[str] = Field(min_length=1)


class AddAssignmentRecipient(BaseModel):
    name: str = Field(min_length=1, max_length=100)


def _records(frame, columns):
    return [
        {column: json_value(row.get(column)) for column in columns}
        for row in frame.to_dict(orient="records")
    ]


def build_overview_router(
    get_provider: Callable[[], LocalDataProvider], *, shared: bool
) -> APIRouter:
    router = APIRouter(prefix="/api/overview", tags=["overview"])
    access = AccessPolicy(shared)

    def authorized_project_name(
        provider: LocalDataProvider, project_id: str, request: Request, *, admin: bool = False
    ) -> str:
        with provider.Session() as session:
            return access.require_project(session, request, project_id, admin=admin).name

    def assignment_recipient_ids(provider, project_id):
        if not shared:
            return provider.get_all_annotators()
        with provider.Session() as session:
            return [
                row.name
                for row in session.query(Annotator)
                .join(
                    AnnotatorProjectAccess, Annotator.name == AnnotatorProjectAccess.annotator_name
                )
                .filter(
                    AnnotatorProjectAccess.project_id == project_id, Annotator.disabled.is_(False)
                )
                .order_by(Annotator.name)
            ]

    def recipient_options(provider, project_id):
        identities = assignment_recipient_ids(provider, project_id)
        with provider.Session() as session:
            return [
                {"id": identity, "username": username_for_identity(session, identity)}
                for identity in identities
            ]

    @router.get(
        "/{project_id}/export",
        response_class=Response,
        responses={200: binary_response("text/csv", "CSV export", headers=ATTACHMENT_HEADER)},
    )
    def export_results(project_id: str, format: str, request: Request):
        provider = get_provider()
        name = authorized_project_name(provider, project_id, request, admin=True)
        if format not in {"manual", "ai"}:
            raise HTTPException(400, "Export format must be manual or ai")

        exporter = (
            provider.export_model_annotations_csv
            if format == "ai"
            else provider.export_annotations_csv
        )
        csv = exporter(project_id).to_csv(index=False)
        project_name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._-") or "project"
        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        filename = f"{'ai_annotations' if format == 'ai' else 'annotations'}_{project_name}_{timestamp}.csv"
        logger.info(
            "CSV export ready project_id=%s format=%s filename=%s bytes=%d",
            project_id,
            format,
            filename,
            len(csv.encode("utf-8")),
        )
        return Response(
            content=csv,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @router.get("/{project_id}/assignments")
    def assignment_summary(project_id: str, request: Request, include_bindings: bool = False):
        provider = get_provider()
        authorized_project_name(provider, project_id, request, admin=True)
        with provider.Session() as session:
            workload = [
                {
                    **{key: value for key, value in row.items() if key != "annotator"},
                    "annotator_id": row["annotator"],
                    "username": username_for_identity(session, row["annotator"]),
                }
                for row in provider.get_assignment_summary(project_id)
            ]
        if not include_bindings:
            return workload
        bindings = provider.list_assignments(project_id)
        with provider.Session() as session:
            for binding in bindings:
                binding["recipient_id"] = binding.pop("recipient", None)
                binding["recipient"] = username_for_identity(session, binding["recipient_id"])
        return {
            "workload": workload,
            "assignments": bindings,
        }

    @router.get("/{project_id}/assignments/preparation-options")
    def assignment_preparation_options(project_id: str, request: Request, lang: str = "en"):
        provider = get_provider()
        authorized_project_name(provider, project_id, request, admin=True)
        recipients = recipient_options(provider, project_id)
        names = [item["id"] for item in recipients]
        usernames = {item["id"]: item["username"] for item in recipients}
        assigned = {
            vid: name
            for name in names
            for vid in provider.get_assigned_video_ids(project_id, name)
        }
        chunks = provider.get_video_chunks(project_id)
        covered = {vid for chunk in chunks for vid in chunk["video_ids"]}
        others = [
            vid
            for vid in provider.get_assignment_video_ids(project_id, species_work_only=True)
            if vid not in covered
        ]
        if others:
            chunks.append({"chunk_id": "other", "label": "", "video_ids": others})
        groups = []
        for chunk in chunks:
            split = {}
            for vid in chunk["video_ids"]:
                split.setdefault(assigned.get(vid), []).append(vid)
            for recipient, ids in split.items():
                groups.append(
                    {
                        "id": f"{chunk['chunk_id']}:{recipient or ''}",
                        "label": chunk["label"],
                        "video_ids": ids,
                        "recipient_id": recipient,
                        "recipient": usernames.get(recipient) if recipient else None,
                        "workload": provider.get_assignment_workload(ids),
                    }
                )
        with provider.Session() as session:
            options = provider.get_assignment_distance_species_options(project_id, lang)
            species = {row.scientific_name: row.id for row in session.query(Species)}
        return {
            "recipients": recipients,
            "can_add_recipient": not shared,
            "species_groups": groups,
            "clear_video_ids": [
                vid for group in groups if not group["recipient"] for vid in group["video_ids"]
            ],
            "distance_species": [
                {"scientific_name": key, "species_id": species[key], "label": label}
                for key, label in options.items()
            ],
        }

    @router.post("/{project_id}/assignments/recipients")
    def add_assignment_recipient(
        project_id: str, payload: AddAssignmentRecipient, request: Request
    ):
        provider = get_provider()
        authorized_project_name(provider, project_id, request, admin=True)
        if shared:
            raise HTTPException(403, "Manage recipients through account management")
        name = payload.name.strip()
        if not name:
            raise HTTPException(422, "Recipient name is required")
        try:
            with provider.Session.begin() as session:
                account = register_account(
                    session,
                    display_name=name,
                    password=None,
                    require_password=False,
                )
                result = {"name": account.name, "username": account.username}
            return result
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.post("/{project_id}/assignments/auto-distribute")
    def assignment_auto_distribute(
        project_id: str, payload: AssignmentRecipientSelection, request: Request
    ):
        provider = get_provider()
        authorized_project_name(provider, project_id, request, admin=True)
        if len(set(payload.recipients)) != len(payload.recipients):
            raise HTTPException(422, "Recipients must be unique")
        if not set(payload.recipients).issubset(
            set(assignment_recipient_ids(provider, project_id))
        ):
            raise HTTPException(422, "Choose valid project recipients")
        mapping, chunks = provider.auto_distribute_flexible(project_id, sorted(payload.recipients))
        return {"mapping": mapping, "chunks": chunks}

    @router.post("/{project_id}/assignments/distance-selection")
    def assignment_distance_selection(
        project_id: str, payload: AssignmentDistanceSelection, request: Request
    ):
        provider = get_provider()
        authorized_project_name(provider, project_id, request, admin=True)
        try:
            return provider.preview_assignment_distance_selection(
                project_id,
                payload.target_species,
                start_time=payload.start_time,
                end_time=payload.end_time,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.post("/{project_id}/assignments/prepare")
    def prepare_assignments(project_id: str, payload: AssignmentPrepareBatch, request: Request):
        provider = get_provider()
        authorized_project_name(provider, project_id, request, admin=True)
        clear_video_ids = tuple(dict.fromkeys(payload.clear_video_ids))
        requested_video_ids = {
            video_id for item in payload.requests for video_id in item.video_ids
        }
        if clear_video_ids and any(item.stage != "species" for item in payload.requests):
            raise HTTPException(422, "Only Species preparation can clear video allocations")
        if requested_video_ids.intersection(clear_video_ids):
            raise HTTPException(422, "A selected Species video cannot also be cleared")
        valid = set(assignment_recipient_ids(provider, project_id))
        recipient_usernames = {
            item["id"]: item["username"] for item in recipient_options(provider, project_id)
        }
        outcomes = []
        for item in payload.requests:
            try:
                if item.stage not in {"species", "distance"} or item.recipient not in valid:
                    raise ValueError("Choose a valid stage and recipient")
                ids = tuple(dict.fromkeys(item.video_ids))
                project_ids = set(provider.get_assignment_video_ids(project_id))
                if not set(ids).issubset(project_ids) or not set(clear_video_ids).issubset(
                    project_ids
                ):
                    raise ValueError("Selected videos changed; refresh the assignment preview")
                if item.stage == "distance":
                    if not item.target_species:
                        raise ValueError("Choose a Distance target species")
                    preview = provider.preview_assignment_distance_selection(
                        project_id,
                        item.target_species,
                        start_time=item.start_time,
                        end_time=item.end_time,
                    )
                    if set(ids) != {row["video_id"] for row in preview["videos"]}:
                        raise ValueError("Distance selection changed; refresh the preview")
                assignment_request = AssignmentRequest(
                    item.recipient,
                    ids,
                    item.stage,
                    item.target_species,
                    item.start_time,
                    item.end_time,
                )
                result = (
                    provider.prepare_species_assignment(
                        project_id, assignment_request, clear_video_ids
                    )
                    if item.stage == "species"
                    else provider.prepare_assignment(project_id, assignment_request)
                )
                outcomes.append(
                    {
                        "ok": True,
                        "status": 201,
                        "id": result.id,
                        "assignment_id": result.assignment_id,
                        "stage": result.stage,
                        "recipient": recipient_usernames.get(
                            result.recipient, "Unknown annotator"
                        ),
                        "video_count": result.video_count,
                        "missing_video_ids": list(result.missing_video_ids),
                    }
                )
            except ValueError as exc:
                message = str(exc)
                outcomes.append(
                    {
                        "ok": False,
                        "status": 409 if "changed" in message.casefold() else 422,
                        "error": message,
                    }
                )
            except Exception:
                outcomes.append(
                    {
                        "ok": False,
                        "status": 500,
                        "error": "Could not prepare this assignment; retry it.",
                    }
                )
        return {"outcomes": outcomes}

    @router.post(
        "/{project_id}/assignments/packages",
        response_class=Response,
        responses={
            200: binary_response(
                "application/zip",
                "ZIP archive containing the selected assignment packages",
                headers=ATTACHMENT_HEADER,
            )
        },
    )
    def download_assignment_packages(
        project_id: str, payload: AssignmentPackages, request: Request
    ):
        provider = get_provider()
        authorized_project_name(provider, project_id, request, admin=True)
        bindings = {
            row["id"]: row
            for row in provider.list_assignments(project_id)
            if row["role"] == "origin"
        }
        if any(identifier not in bindings for identifier in payload.assignment_ids):
            raise HTTPException(404, "Assignment package not found")
        import io
        import zipfile

        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as output:
            for identifier in payload.assignment_ids:
                row = bindings[identifier]
                try:
                    package = provider.export_assignment(identifier)
                except ValueError as exc:
                    raise HTTPException(422, "Could not create an assignment package") from exc
                output.writestr(f"{package_stem(row)}.zip", package)
        return Response(
            content=archive.getvalue(),
            media_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="assignments.zip"'},
        )

    @router.post("/{project_id}/assignments/return/preview")
    def preview_assignment_return(
        project_id: str,
        request: Request,
        file: UploadFile = File(...),
        policy: str = Form("use_imported"),
    ):
        provider = get_provider()
        authorized_project_name(provider, project_id, request, admin=True)
        data = file.file.read()
        try:
            from dataclasses import asdict

            result = asdict(provider.preview_assignment_return(project_id, data, policy))
            if result.get("recipient"):
                with provider.Session() as session:
                    result["recipient"] = username_for_identity(session, result["recipient"])
            return result
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.post("/{project_id}/assignments/return/accept")
    def accept_assignment_return(
        project_id: str,
        request: Request,
        file: UploadFile = File(...),
        policy: str = Form(...),
        preview_token: str = Form(...),
    ):
        provider = get_provider()
        authorized_project_name(provider, project_id, request, admin=True)
        data = file.file.read()
        try:
            result = provider.accept_assignment_return(project_id, data, policy, preview_token)
            from dataclasses import asdict

            payload = asdict(result)
            if payload.get("recipient"):
                with provider.Session() as session:
                    payload["recipient"] = username_for_identity(session, payload["recipient"])
            return payload
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.get(
        "/{project_id}/assignments/{assignment_id}/package",
        response_class=Response,
        responses={
            200: binary_response(
                "application/zip", "Frozen assignment package ZIP", headers=ATTACHMENT_HEADER
            )
        },
    )
    def download_assignment_package(project_id: str, assignment_id: str, request: Request):
        provider = get_provider()
        authorized_project_name(provider, project_id, request, admin=True)
        binding = next(
            (row for row in provider.list_assignments(project_id) if row["id"] == assignment_id),
            None,
        )
        if binding is None or binding["role"] != "origin":
            raise HTTPException(404, "Assignment package not found")
        try:
            archive = provider.export_assignment(assignment_id)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        stem = package_stem(binding)
        return Response(
            content=archive,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{stem}.zip"'},
        )

    @router.get("/{project_id}/distance-export/species")
    def distance_export_species(project_id: str, request: Request, lang: str = "en"):
        provider = get_provider()
        authorized_project_name(provider, project_id, request, admin=True)
        return provider.get_distance_target_species_options(project_id, lang)

    @router.get("/{project_id}/distance-export/preview")
    def preview_distance_export(
        project_id: str,
        species_id: str,
        request: Request,
        start_time: str | None = None,
        end_time: str | None = None,
    ):
        provider = get_provider()
        authorized_project_name(provider, project_id, request, admin=True)
        try:
            return provider.preview_distance_export(
                project_id, species_id, start_time=start_time, end_time=end_time
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.post(
        "/{project_id}/distance-export",
        response_class=Response,
        responses={
            200: binary_response(
                "text/tab-separated-values", "Distance measurements TSV", headers=ATTACHMENT_HEADER
            )
        },
    )
    def download_distance_export(
        project_id: str, selection: DistanceExportSelection, request: Request
    ):
        provider = get_provider()
        name = authorized_project_name(provider, project_id, request, admin=True)
        try:
            content = provider.export_distance_measurements(project_id, selection.task_ids)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        project_name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._-") or "project"
        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        filename = f"distance_measurements_{project_name}_{timestamp}.tsv"
        return Response(
            content=content,
            media_type="text/tab-separated-values",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @router.get(
        "/{project_id}/deployment-thumbnail",
        response_class=Response,
        responses={
            200: binary_response(
                "image/jpeg",
                "Cached deployment thumbnail image",
                headers={"Cache-Control": "Private cache lifetime for this thumbnail."},
            )
        },
    )
    def deployment_thumbnail(project_id: str, deployment_id: str, request: Request):
        provider = get_provider()
        authorized_project_name(provider, project_id, request)
        footage = provider.get_overview_stats(project_id).get("deployment_footage", [])
        row = next(
            (item for item in footage if (item.get("deployment_id") or "") == deployment_id),
            None,
        )
        path_value = row.get("sample_video_path") if row else None
        path = Path(normalize_path_str(path_value)) if path_value else None
        if path is None or not path.is_file():
            raise HTTPException(404, "Preview unavailable")
        return video_thumbnail(path, provider.db_dir / "distance-thumbnails")

    @router.get(
        "/{project_id}/assignment-return",
        response_class=Response,
        responses={
            200: binary_response(
                "application/zip", "Working assignment return ZIP", headers=ATTACHMENT_HEADER
            )
        },
    )
    def assignment_return(project_id: str, request: Request):
        provider = get_provider()
        authorized_project_name(provider, project_id, request)
        binding = next(
            (row for row in provider.list_assignments(project_id) if row["role"] == "working"),
            None,
        )
        if binding is None:
            raise HTTPException(404, "No working assignment is attached to this project")
        try:
            archive = provider.export_assignment_return(project_id)
        except Exception as exc:
            raise HTTPException(422, str(exc)) from exc
        return Response(
            content=archive,
            media_type="application/zip",
            headers={
                "Content-Disposition": (
                    f'attachment; filename="{package_stem(binding, exported_at=datetime.now(timezone.utc))}.zip"'
                )
            },
        )

    @router.get("")
    def get_overview(project_id: str, request: Request):
        provider = get_provider()
        name = authorized_project_name(provider, project_id, request)

        stats = provider.get_overview_stats(project_id)
        videos = stats.get("videos", {})
        labeling = stats.get("labeling", {})
        species_names_en = provider.get_species_display_map("en", project_id)
        species_names_fr = provider.get_species_display_map("fr", project_id)

        def display_names(scientific_name: str) -> dict[str, str | None]:
            english = species_names_en.get(scientific_name, scientific_name).removesuffix(
                f" ({scientific_name})"
            )
            french = species_names_fr.get(scientific_name, scientific_name).removesuffix(
                f" ({scientific_name})"
            )
            return {
                "display_name": english,
                "display_name_fr": french if french != scientific_name else None,
            }

        species_counts = [
            {
                **row,
                **display_names(row["species"]),
            }
            for row in stats.get("species_counts", [])
        ]
        distance_progress = [
            {
                **row,
                **display_names(row["scientific_name"]),
            }
            for row in provider.get_distance_review_progress(project_id)
        ]
        deployments = provider.get_project_deployments(project_id)
        deployment_names = {row["id"]: row for row in deployments}
        footage = []
        for row in stats.get("deployment_footage", []):
            deployment = deployment_names.get(row.get("deployment_id"))
            footage.append(
                {
                    "id": row.get("deployment_id"),
                    "thumbnail_url": (
                        deployment_thumbnail_url(project_id, row.get("deployment_id"))
                        if row.get("sample_video_path")
                        else None
                    ),
                    "name": (
                        deployment.get("name") or deployment["deployment_id"]
                        if deployment
                        else "Unresolved deployment"
                    ),
                    "total_videos": json_value(row.get("total_videos")) or 0,
                    "reference_videos": json_value(row.get("reference_videos")) or 0,
                    "labeled": json_value(row.get("labeled")) or 0,
                    "hours": json_value(row.get("hours")) or 0,
                }
            )

        can_export = access.can_manage(request)
        workload = None
        working_assignment = None
        with provider.Session() as session:
            if can_export:
                workload = [
                    {
                        **{key: value for key, value in row.items() if key != "annotator"},
                        "annotator_id": row["annotator"],
                        "username": username_for_identity(session, row["annotator"]),
                    }
                    for row in provider.get_assignment_summary(project_id)
                ]
            working_row = next(
                (row for row in provider.list_assignments(project_id) if row["role"] == "working"),
                None,
            )
            if working_row:
                working_assignment = {
                    "assignment_reference": working_row["assignment_reference"],
                    "stage": working_row["stage"],
                    "target_species": working_row["target_species"],
                    "recipient": username_for_identity(session, working_row["recipient"]),
                    "video_count": working_row["video_count"],
                }
        return {
            "project": {"id": project_id, "name": name},
            "working_assignment": working_assignment,
            "can_export": can_export,
            "assignment_workload": workload,
            "locations": json_value(provider.get_video_locations(project_id)),
            "videos": json_value(videos),
            "labeling": json_value(labeling),
            "missing_videos": _records(stats.get("missing_videos"), ["video_path", "camera_id"])
            if stats.get("missing_videos") is not None
            else [],
            "species_counts": json_value(species_counts),
            "distance_progress": json_value(distance_progress),
            "deployments": footage,
            "deployment_summary": json_value(provider.get_deployment_summary(project_id)),
        }

    return router
