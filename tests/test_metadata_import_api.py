import csv
import io

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from review_app.backend.db.models import Video
from review_app.lan import access, metadata_import_api


def csv_upload(*rows):
    buffer = io.StringIO()
    csv.writer(buffer).writerows(rows)
    return {"file": ("metadata.csv", buffer.getvalue(), "text/csv")}


@pytest.mark.parametrize("shared", [False, True])
def test_video_metadata_import(provider_with_project, monkeypatch, shared):
    provider, project, _ = provider_with_project
    video_id = provider.get_video_queue({}, active_project_id=project.id)[0]
    with provider.Session() as session:
        path = session.get(Video, video_id).video_path
    folder, filename = path.rsplit("/", 1)
    app = FastAPI()
    role = "annotator"

    @app.middleware("http")
    async def set_account(request, call_next):
        request.state.account = type("Account", (), {"role": role})()
        return await call_next(request)

    monkeypatch.setattr(access, "account_projects", lambda *_: {project.id})
    app.include_router(
        metadata_import_api.build_metadata_import_router(lambda: provider, shared=shared)
    )
    client = TestClient(app)
    url = f"/api/metadata-import/{project.id}"
    standard = csv_upload(
        ["path", "created_at", "latitude", "longitude"],
        [path, "2024-06-01T08:30:00Z", 46.9, 7.4],
    )
    if shared:
        assert client.post(f"{url}/apply", files=standard).status_code == 403
        role = "admin"

    assert client.post(f"{url}/inspect", files=standard).json()["standard"]
    assert client.post(f"{url}/apply", files=standard).json() == {"updated": 1, "skipped": 0}
    external = csv_upload(
        ["Directory", "File", "North", "East"],
        [folder, filename, 111325.142866, 111319.490793],
        ["missing", "unknown.mp4", 0, 0],
    )
    mapping = {
        "folder_col": "Directory",
        "file_col": "File",
        "lat_col": "North",
        "lon_col": "East",
        "source_epsg": "3857",
    }
    assert not client.post(f"{url}/inspect", files=external).json()["standard"]
    preview = client.post(f"{url}/preview", files=external, data=mapping)
    assert preview.json()["matched"] == preview.json()["unmatched"] == 1
    with provider.Session() as session:
        video = session.get(Video, video_id)
        assert video.latitude == 46.9
        assert video.created_at.year == 2024
    invalid = client.post(f"{url}/apply", files=external, data={**mapping, "lat_col": "Unknown"})
    assert invalid.status_code == 422
    assert client.post(f"{url}/apply", files=external, data=mapping).json() == {
        "updated": 1,
        "skipped": 1,
    }
    with provider.Session() as session:
        video = session.get(Video, video_id)
        assert video.latitude == pytest.approx(1.0)
        assert video.longitude == pytest.approx(1.0)
