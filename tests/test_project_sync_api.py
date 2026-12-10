import time
from pathlib import Path
from threading import Event

from fastapi.testclient import TestClient
from review_app.backend.provider.local_data_provider import LocalDataProvider
from review_app.lan import project_setup_api
from review_app.lan.server import create_app


def test_project_sync_uses_all_project_roots_and_deduplicates(tmp_db, monkeypatch):
    first_root = tmp_db["video_dir"]
    second_root = tmp_db["root"] / "second-videos"
    second_root.mkdir()
    provider = LocalDataProvider(data_dir=tmp_db["root"] / "workspace")
    project = provider.create_project("Multi-root", str(first_root))
    provider.add_project_dir(project.id, str(second_root))

    class VideoTools:
        available = True
        missing: list[str] = []

    monkeypatch.setattr(project_setup_api, "check_video_tools", lambda: VideoTools())
    started_sync = Event()
    finish_sync = Event()
    calls: list[dict] = []

    def sync_videos(**kwargs):
        calls.append(kwargs)
        started_sync.set()
        finish_sync.wait(timeout=5)
        return {"scanned": 0, "added": 0, "updated": 0}

    monkeypatch.setattr(provider, "sync_videos", sync_videos)
    app = create_app(provider, None, "local", Path(__file__).parents[1] / "frontend", shared=False)
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 12345))
    assert client.post("/api/auth/register", json={"display_name": "Reviewer"}).status_code == 200
    try:
        first = client.post(f"/api/projects/{project.id}/sync")
        assert first.status_code == 200
        assert started_sync.wait(timeout=2)
        duplicate = client.post(f"/api/projects/{project.id}/sync")
        assert duplicate.status_code == 200
        assert duplicate.json() == first.json()

        finish_sync.set()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            state = client.get(f"/api/projects/{project.id}/sync/{first.json()['job_id']}").json()
            if state["status"] != "running":
                break
            time.sleep(0.01)
        assert state["status"] == "complete"
        assert len(calls) == 1
        assert calls[0]["active_project_id"] == project.id
        assert "video_dir" not in calls[0]
        assert {Path(row.path) for row in provider.get_project_dirs(project.id)} == {
            first_root,
            second_root,
        }
    finally:
        finish_sync.set()
        client.close()
