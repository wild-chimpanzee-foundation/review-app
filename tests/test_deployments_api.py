from pathlib import Path

from fastapi.testclient import TestClient
from review_app.backend.db.models import Tag, Video, VideoTag
from review_app.backend.provider.local_data_provider import LocalDataProvider
from review_app.lan.server import create_app
from sqlalchemy import select


def test_local_deployment_inventory_api_and_project_scoped_edits(tmp_db):
    provider = LocalDataProvider(data_dir=tmp_db["root"] / "workspace")
    first = provider.create_project("First", str(tmp_db["video_dir"]))
    second = provider.create_project("Second", str(tmp_db["video_dir"]))
    app = create_app(provider, None, "local", Path(__file__).parents[1] / "frontend", shared=False)
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 12345))
    assert client.post("/api/auth/register", json={"display_name": "Reviewer"}).status_code == 200

    payload = {"deployment_id": "cam-a/day-1", "name": "Day one"}
    created = client.post("/api/deployments", params={"project_id": first.id}, json=payload)
    assert created.status_code == 200
    deployment_id = created.json()["id"]

    inventory = client.get("/api/deployments", params={"project_id": first.id})
    assert inventory.status_code == 200
    result = inventory.json()
    assert result["can_manage"] is True
    assert result["deployments"][0]["id"] == deployment_id
    assert result["deployments"][0]["total_videos"] == 0
    assert result["deployments"][0]["hours"] == 0
    assert isinstance(result["folders"], list)

    clip = tmp_db["video_dir"] / "cam-a" / "day-1" / "clip.mp4"
    clip.parent.mkdir(parents=True)
    clip.touch()
    with provider.Session.begin() as session:
        session.add(
            Video(
                video_id="clip",
                project_id=first.id,
                deployment_id=deployment_id,
                video_path=str(clip),
                duration_sec=60,
            )
        )
    result = client.get("/api/deployments", params={"project_id": first.id}).json()
    assert result["deployments"][0]["total_videos"] == 1
    assert result["deployments"][0]["thumbnail_url"]
    folder_params = {"project_id": first.id, "folder_id": result["folders"][0]["id"]}
    clips = client.get(f"/api/deployments/{deployment_id}/folder-clips", params=folder_params)
    assert clips.status_code == 200
    assert clips.json()["clips"][0]["id"] == "clip"
    folder = client.get(
        f"/api/deployments/{deployment_id}/folder-clips",
        params=folder_params | {"whole_folder": True},
    ).json()
    assert folder["folder"] == "cam-a/day-1"
    assert folder["deployments"][0]["reasons"] == ["Similar folder name"]
    unavailable = client.get(
        "/api/deployments/wrong-deployment/folder-clips", params=folder_params
    )
    assert unavailable.status_code == 404

    changed = client.patch(
        f"/api/deployments/{deployment_id}",
        params={"project_id": first.id},
        json={"deployment_id": "cam-a/day-1", "name": "Updated"},
    )
    assert changed.status_code == 200
    cross_project = client.patch(
        f"/api/deployments/{deployment_id}",
        params={"project_id": second.id},
        json={"deployment_id": "cam-a/day-1", "name": "Hijacked"},
    )
    assert cross_project.status_code == 404
    assert provider.get_project_deployments(first.id)[0]["name"] == "Updated"

    target_id = provider.save_deployment(first.id, {"deployment_id": "cam-b/day-1"})
    comparison = client.get(
        f"/api/deployments/{deployment_id}/comparison-clips",
        params={"project_id": first.id, "source_folder": "cam-a/day-2"},
    )
    assert comparison.status_code == 200 and comparison.json()["clips"][0]["id"] == "clip"
    assert comparison.json()["clips"][0]["path_comparison"][-1] == [
        [{"text": "day-", "changed": False}, {"text": "2", "changed": True}],
        [{"text": "day-", "changed": False}, {"text": "1", "changed": True}],
    ]
    preview_url = "/api/deployments/folder-assignment/preview"
    apply_url = "/api/deployments/folder-assignment/apply"
    payload = {"target_id": target_id, "video_ids": []}
    outside_selection = client.post(
        preview_url, params=folder_params, json=payload | {"video_ids": ["unknown-clip"]}
    )
    assert outside_selection.status_code == 422
    foreign_target = provider.save_deployment(second.id, {"deployment_id": "foreign"})
    assert (
        client.post(
            preview_url, params=folder_params, json=payload | {"target_id": foreign_target}
        ).status_code
        == 422
    )
    preview = client.post(preview_url, params=folder_params, json=payload)
    assert preview.status_code == 200, preview.text
    assert preview.json()["changed"] == 1
    assert preview.json()["rows"][0]["count"] == 1
    clip_preview = client.post(
        preview_url, params=folder_params, json=payload | {"video_ids": ["clip"]}
    )
    assert clip_preview.status_code == 200, clip_preview.text
    assert clip_preview.json()["rows"][0]["name"] == "clip.mp4"
    stale = client.post(apply_url, params=folder_params, json=payload | {"fingerprint": "stale"})
    assert stale.status_code == 409
    with provider.Session() as session:
        assert session.get(Video, "clip").deployment_id == deployment_id

    applied = client.post(
        apply_url,
        params=folder_params,
        json=payload | {"fingerprint": preview.json()["fingerprint"]},
    )
    assert applied.status_code == 200, applied.text
    with provider.Session() as session:
        assert session.get(Video, "clip").deployment_id == target_id


def test_reference_folder_availability_review_api(tmp_db):
    provider = LocalDataProvider(data_dir=tmp_db["root"] / "workspace")
    root = tmp_db["video_dir"]
    reference = root / "cam-orphan_ref" / "reference.mp4"
    reference.parent.mkdir(parents=True)
    reference.touch()
    project = provider.create_project("Reference only", str(root))
    with provider.Session.begin() as session:
        reference_tag = session.scalar(select(Tag).where(Tag.key == "reference_video"))
        session.add(
            Video(
                video_id="orphan-reference",
                project_id=project.id,
                video_path=str(reference),
                folder_camera_label="cam-orphan_ref",
            )
        )
        session.add(VideoTag(video_id="orphan-reference", tag_id=reference_tag.id))
    app = create_app(provider, None, "local", Path(__file__).parents[1] / "frontend", shared=False)
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 12345))
    assert client.post("/api/auth/register", json={"display_name": "Reviewer"}).status_code == 200

    inventory = client.get("/api/deployments", params={"project_id": project.id}).json()
    folder = next(row for row in inventory["folders"] if row["unmatched_references"])
    params = {"project_id": project.id, "folder_id": folder["id"]}
    folder_review = client.get(
        "/api/deployments/_review/folder-clips", params=params | {"whole_folder": True}
    )
    assert folder_review.status_code == 200
    assert folder_review.json()["needs_reference_review"] is True
    assert folder_review.json()["ordinary_unavailable"] is False

    unavailable = client.post(
        "/api/deployments/folder-review/availability",
        params=params,
        json={"note": "No ordinary footage"},
    )
    assert unavailable.status_code == 200, unavailable.text
    assert unavailable.json() == {
        "needs_reference_review": False,
        "ordinary_unavailable": True,
        "review_note": "No ordinary footage",
    }

    reopened = client.post(
        "/api/deployments/folder-review/availability", params=params, json={"note": None}
    )
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["needs_reference_review"] is True
    assert reopened.json()["ordinary_unavailable"] is False
