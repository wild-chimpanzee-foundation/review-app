from __future__ import annotations

from review_app.backend.db.models import (
    Annotator,
    AnnotatorProjectAccess,
    Deployment,
    LegacyAnnotatorAlias,
    Video,
    VideoAssignment,
)
from review_app.lan.species_review_api import QueueRequest, build_species_review_router
from starlette.requests import Request


def test_assigned_to_me_includes_account_and_legacy_assignment_ids(provider_with_project):
    provider, project, _directory = provider_with_project
    video_ids = provider.get_video_queue({}, active_project_id=project.id)
    assert len(video_ids) >= 2
    account_name = "a-account-reviewer"
    legacy_id = "z-legacy-reviewer"
    with provider.Session.begin() as session:
        session.add_all(
            [
                Annotator(
                    name=account_name,
                    display_name="Shared reviewer",
                    role="annotator",
                    disabled=False,
                ),
                Annotator(name=legacy_id, display_name="Old reviewer"),
            ]
        )
        session.add(AnnotatorProjectAccess(annotator_name=account_name, project_id=project.id))
        session.add(LegacyAnnotatorAlias(legacy_id=legacy_id, annotator_name=account_name))
        z_deployment = session.get(Deployment, session.get(Video, video_ids[0]).deployment_id)
        z_deployment.deployment_id = "Camera Z"
        a_deployment = Deployment(project_id=project.id, deployment_id="Camera A")
        session.add(a_deployment)
        session.flush()
        session.get(Video, video_ids[1]).deployment_id = a_deployment.id
        session.add_all(
            [
                VideoAssignment(video_id=video_ids[0], assigned_to=account_name),
                VideoAssignment(video_id=video_ids[1], assigned_to=legacy_id),
            ]
        )

    router = build_species_review_router(lambda: provider, shared=True, annotator=None)
    queue_endpoint = next(
        route.endpoint for route in router.routes if route.path == "/api/species-review/queue"
    )
    request = Request(
        {
            "type": "http",
            "state": {
                "account": type("Account", (), {"name": account_name, "role": "annotator"})()
            },
        }
    )

    result = queue_endpoint(
        QueueRequest(
            project_id=project.id,
            filters={
                "assigned_to_me": True,
                "selected_sort": "camera",
                "selected_sort_direction": "asc",
            },
        ),
        request,
    )

    assert [item["camera"] for item in result["items"]] == ["Camera A", "Camera Z"]
    assert [item["id"] for item in result["items"]] == [video_ids[1], video_ids[0]]
    assert result["total"] == 2
