import io
import zipfile

from fastapi import FastAPI
from fastapi.testclient import TestClient
from review_app.backend.db.models import Annotator, AnnotatorProjectAccess
from review_app.lan.overview_api import build_overview_router


def _client(provider, *, shared=False, role="admin"):
    app = FastAPI()
    if shared:

        @app.middleware("http")
        async def set_account(request, call_next):
            request.state.account = type("Account", (), {"role": role, "name": "admin"})()
            return await call_next(request)

    app.include_router(build_overview_router(lambda: provider, shared=shared))
    return TestClient(app)


def test_preparation_options_only_lists_project_granted_recipients(provider_with_project):
    provider, project, _ = provider_with_project
    other = provider.create_project("Other project", "")
    with provider.Session.begin() as session:
        session.add_all(
            [
                Annotator(name="granted", role="annotator"),
                Annotator(name="other", role="annotator"),
                AnnotatorProjectAccess(annotator_name="granted", project_id=project.id),
                AnnotatorProjectAccess(annotator_name="other", project_id=other.id),
            ]
        )
    response = _client(provider, shared=True).get(
        f"/api/overview/{project.id}/assignments/preparation-options"
    )
    assert response.status_code == 200
    assert response.json()["recipients"] == ["granted"]
    assert response.json()["can_add_recipient"] is False


def test_distance_prepare_rejects_stale_preview_and_mixed_outcomes_are_retryable(
    provider_with_project, monkeypatch
):
    provider, project, _ = provider_with_project
    ids = provider.get_assignment_video_ids(project.id, species_work_only=True)
    provider.add_annotator("valid")
    app_client = _client(provider)

    monkeypatch.setattr(
        provider,
        "preview_assignment_distance_selection",
        lambda *_args, **_kwargs: {
            "videos": [{"video_id": "changed"}],
            "unknown_time_count": 0,
            "unresolved_camera_count": 0,
        },
    )
    url = f"/api/overview/{project.id}/assignments/prepare"
    stale = app_client.post(
        url,
        json={
            "requests": [
                {
                    "stage": "distance",
                    "recipient": "valid",
                    "target_species": "deer",
                    "video_ids": [ids[0]],
                }
            ]
        },
    )
    assert stale.status_code == 200
    assert stale.json()["outcomes"] == [
        {
            "ok": False,
            "status": 409,
            "error": "Distance selection changed; refresh the preview",
        }
    ]
    assert provider.list_assignments(project.id) == []

    mixed = app_client.post(
        url,
        json={
            "requests": [
                {"stage": "species", "recipient": "removed", "video_ids": [ids[0]]},
                {"stage": "species", "recipient": "valid", "video_ids": [ids[0]]},
            ]
        },
    )
    outcomes = mixed.json()["outcomes"]
    assert [row["ok"] for row in outcomes] == [False, True]
    assert "recipient" in outcomes[0]["error"].lower()
    assert len(provider.list_assignments(project.id)) == 1

    provider.add_annotator("removed")
    retried = app_client.post(
        url,
        json={"requests": [{"stage": "species", "recipient": "removed", "video_ids": [ids[1]]}]},
    )
    assert retried.json()["outcomes"][0]["ok"] is True
    assert len(provider.list_assignments(project.id)) == 2


def test_species_clear_is_scoped_and_happens_with_successful_preparation(provider_with_project):
    provider, project, _ = provider_with_project
    ids = provider.get_assignment_video_ids(project.id, species_work_only=True)
    provider.add_annotator("previous")
    provider.add_annotator("recipient")
    with provider.engine.begin() as conn:
        provider.set_assignments_bulk(conn, {ids[1]: "previous"})
    client = _client(provider)
    url = f"/api/overview/{project.id}/assignments/prepare"

    failed = client.post(
        url,
        json={
            "requests": [{"stage": "species", "recipient": "invalid", "video_ids": [ids[0]]}],
            "clear_video_ids": [ids[1]],
        },
    )
    assert failed.json()["outcomes"][0]["ok"] is False
    assert provider.get_assigned_video_ids(project.id, "previous") == [ids[1]]

    response = client.post(
        url,
        json={
            "requests": [{"stage": "species", "recipient": "recipient", "video_ids": [ids[0]]}],
            "clear_video_ids": [ids[1]],
        },
    )
    assert response.json()["outcomes"][0]["ok"] is True
    assert provider.get_assigned_video_ids(project.id, "recipient") == [ids[0]]

    overlap = client.post(
        url,
        json={
            "requests": [{"stage": "species", "recipient": "recipient", "video_ids": [ids[0]]}],
            "clear_video_ids": [ids[0]],
        },
    )
    assert overlap.status_code == 422
    distance_clear = client.post(
        url,
        json={
            "requests": [
                {
                    "stage": "distance",
                    "recipient": "recipient",
                    "target_species": "deer",
                    "video_ids": [ids[0]],
                }
            ],
            "clear_video_ids": [ids[1]],
        },
    )
    assert distance_clear.status_code == 422


def test_package_batch_contains_frozen_assignment_zip_bytes(provider_with_project):
    from review_app.backend.annotation_package.scope import AssignmentRequest

    provider, project, _ = provider_with_project
    ids = provider.get_assignment_video_ids(project.id)
    first = provider.prepare_assignment(project.id, AssignmentRequest("one", (ids[0],)))
    second = provider.prepare_assignment(project.id, AssignmentRequest("two", (ids[1],)))
    expected = {
        first.id: provider.export_assignment(first.id),
        second.id: provider.export_assignment(second.id),
    }
    response = _client(provider).post(
        f"/api/overview/{project.id}/assignments/packages",
        json={"assignment_ids": list(expected)},
    )
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert len(archive.namelist()) == 2
        assert {archive.read(name) for name in archive.namelist()} == set(expected.values())
    assert (
        _client(provider)
        .post(
            f"/api/overview/{project.id}/assignments/packages",
            json={"assignment_ids": ["missing"]},
        )
        .status_code
        == 404
    )
