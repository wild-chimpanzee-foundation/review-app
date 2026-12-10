import json
import zipfile
from io import BytesIO

from fastapi import FastAPI
from fastapi.testclient import TestClient
from review_app.backend.db.models import Video
from review_app.lan import access
from review_app.lan.species_video_export_api import build_species_video_export_router


def test_species_video_export_matches_provider_copy_contents(
    provider_with_project, monkeypatch, tmp_path
):
    provider, project, root = provider_with_project
    video_id = provider.get_assignment_video_ids(project.id)[0]
    provider.update_manual_review(
        video_id, [{"species": "deer", "count": 1}], active_project_id=project.id
    )
    missing = provider.get_assignment_video_ids(project.id)[1]
    provider.update_manual_review(
        missing, [{"species": "deer", "count": 1}], active_project_id=project.id
    )
    with provider.Session.begin() as session:
        session.get(Video, missing).is_missing = True
    expected_dir = tmp_path / "provider"
    provider.export_videos_by_species(
        project.id, ["deer"], {"deer": "Red Deer"}, output_dir=str(expected_dir)
    )
    expected_files = {
        path.relative_to(next(expected_dir.iterdir())).as_posix(): path.read_bytes()
        for path in expected_dir.rglob("*")
        if path.is_file()
    }
    monkeypatch.setattr(access, "account_projects", lambda *_: {project.id})
    app = FastAPI()
    role = "admin"

    @app.middleware("http")
    async def set_account(request, call_next):
        request.state.account = type("Account", (), {"role": role, "name": "reviewer"})()
        return await call_next(request)

    app.include_router(build_species_video_export_router(lambda: provider, shared=True))
    client = TestClient(app)
    options = client.get(f"/api/overview/{project.id}/species-video-export/options?lang=en")
    assert options.status_code == 200
    assert [row["scientific_name"] for row in options.json()["species"]] == ["deer"]

    role = "annotator"
    assert (
        client.post(
            f"/api/overview/{project.id}/species-video-export", json={"species_names": ["deer"]}
        ).status_code
        == 403
    )
    role = "admin"
    response = client.post(
        f"/api/overview/{project.id}/species-video-export", json={"species_names": ["deer"]}
    )
    assert response.status_code == 200
    assert response.headers["x-copied-count"] == "1"
    with zipfile.ZipFile(BytesIO(response.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        actual_files = {
            name: archive.read(name) for name in archive.namelist() if name != "manifest.json"
        }
    assert manifest["copied_count"] == 1
    assert manifest["missing_count"] == 1
    assert actual_files == expected_files


def test_species_video_export_rejects_unannotated_species(provider_with_project):
    provider, project, _root = provider_with_project
    app = FastAPI()
    app.include_router(build_species_video_export_router(lambda: provider, shared=False))
    response = TestClient(app).post(
        f"/api/overview/{project.id}/species-video-export", json={"species_names": ["deer"]}
    )
    assert response.status_code == 422
