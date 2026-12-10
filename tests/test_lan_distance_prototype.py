from datetime import datetime
from pathlib import Path

from httpx import ASGITransport, AsyncClient
from review_app.backend.db.models import ReferenceVideo, Video
from review_app.lan.server import create_app


async def test_distance_prototype_saves_reject_stale_edits_and_scope_media(
    distance_data, tmp_path
):
    data = distance_data
    provider = data["dp"]
    task_id = data["individual"]["task_id"]
    video_id = data["videos"][0]
    reference_id = data["reference"]["id"]
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"0123456789")
    with provider.Session.begin() as session:
        session.get(Video, video_id).video_path = str(clip)
        reference = session.get(ReferenceVideo, reference_id)
        unique_path = tmp_path / "reference.mp4"
        unique_path.write_bytes(clip.read_bytes())
        reference.video_path = str(unique_path)
        session.add(
            Video(
                video_id="lan-reference",
                project_id=data["project"].id,
                video_path=str(unique_path),
                deployment_id=reference.deployment_id,
                duration_sec=10,
            )
        )
    provider.set_video_tags("lan-reference", ["reference_video"])
    provider.verify_distance_recording_time(task_id, datetime(2026, 1, 1), "alice")
    app = create_app(provider, {task_id}, "alice", Path(tmp_path))
    url = f"/api/tasks/{task_id}"
    async with AsyncClient(
        transport=ASGITransport(app=app, client=("127.0.0.1", 50000)),
        base_url="http://127.0.0.1",
    ) as client:
        registered = await client.post("/api/auth/register", json={"display_name": "Alice"})
        assert registered.status_code == 200, registered.text
        assert (await client.get("/api/tasks")).json()[0]["id"] == task_id
        initial = (await client.get(url)).json()
        anchor = {
            "kind": "anchor",
            "revision": initial["revision"],
            "individual_id": data["individual"]["id"],
            "offset_ms": 500,
            "anchor": {"x": 0.1, "y": 0.1, "width": 0.2, "height": 0.2},
        }
        result = await client.post(url, json=anchor)
        assert result.status_code == 200, result.text
        assert (await client.post(url, json=anchor)).status_code == 409
        sample = {
            "kind": "sample",
            "revision": result.json()["revision"],
            "individual_id": data["individual"]["id"],
            "offset_ms": initial["offsets"][0],
            "reference_frame_id": data["frame"]["id"],
        }
        result = await client.post(url, json=sample)
        assert result.status_code == 200, result.text
        reloaded = (await client.get(url)).json()
        assert reloaded["revision"] == result.json()["revision"]
        assert reloaded["individuals"][0]["anchor_width"] == 0.2
        assert reloaded["samples"][0]["reference_frame_id"] == data["frame"]["id"]
        frame_id = data["frame"]["id"]
        moved = await client.post(
            url,
            json={
                "kind": "move-reference",
                "revision": reloaded["revision"],
                "frame_id": frame_id,
                "playback_ms": 4000.1,
            },
        )
        assert moved.status_code == 200, moved.text
        assert any(
            row["id"] == frame_id and row["offset_ms"] == 4000
            for reference in moved.json()["references"]
            for row in reference["frames"]
        )
        retire = {"kind": "retire-reference", "frame_id": frame_id}
        assert (
            await client.post(url, json={**retire, "revision": reloaded["revision"]})
        ).status_code == 409
        removed = await client.post(url, json={**retire, "revision": moved.json()["revision"]})
        assert removed.status_code == 200, removed.text
        assert all(
            row["id"] != frame_id
            for reference in removed.json()["references"]
            for row in reference["frames"]
        )
        assert removed.json()["samples"][0]["reference_frame_id"] == frame_id
        assert (await client.get("/api/tasks/unallocated")).status_code == 404
        for media_id in (video_id, reference_id):
            media = await client.get(f"{url}/media/{media_id}", headers={"Range": "bytes=2-4"})
            assert media.status_code == 206
            assert media.content == b"234"

    async with AsyncClient(
        transport=ASGITransport(app=app, client=("192.0.2.1", 50000)),
        base_url="http://127.0.0.1",
    ) as client:
        assert (await client.get("/api/tasks")).status_code == 403
