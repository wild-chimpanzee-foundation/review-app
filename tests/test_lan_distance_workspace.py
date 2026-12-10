"""Integration regressions for unrestricted browser Distance task workflows."""

from datetime import datetime

import httpx
import pytest
from review_app.backend.db.models import DistanceReviewTask, ReferenceVideo
from review_app.lan.server import create_app


@pytest.mark.asyncio
async def test_unrestricted_tasks_navigate_across_videos_and_filter_project(
    distance_data, tmp_path
):
    data = distance_data
    dp = data["dp"]
    # Add a second project with an enabled Distance species and a separate video.
    other = dp.create_project("Other Project", data["directory"].path)
    dp.set_distance_review_species(other.id, ["deer"])
    app = create_app(dp, None, "alice", tmp_path)
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50000))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        registered = await client.post("/api/auth/register", json={"display_name": "Alice"})
        assert registered.status_code == 200, registered.text
        catalog = (await client.get("/api/catalog")).json()
        assert {project["id"] for project in catalog["projects"]} >= {data["project"].id, other.id}
        assert (await client.get("/api/tasks")).status_code == 422
        all_tasks = (await client.get("/api/tasks", params={"project": data["project"].id})).json()
        assert len(all_tasks) >= 2
        assert all(row["id"] and row["species_id"] == data["species_id"] for row in all_tasks)
        assert len({row["name"] for row in all_tasks}) >= 2
        assert (await client.get("/api/tasks", params={"project": other.id})).json() == []
        task = all_tasks[0]
        with dp.Session() as session:
            reference_count = session.query(ReferenceVideo).count()
        state = await client.get(f"/api/tasks/{task['id']}")
        assert state.status_code == 200
        with dp.Session() as session:
            assert session.query(ReferenceVideo).count() == reference_count
        assert state.json()["id"] == task["id"]
        assert state.json()["project_id"] == data["project"].id


@pytest.mark.asyncio
async def test_task_reads_are_read_only_and_browser_preparation_discovers_tasks(
    distance_data, tmp_path
):
    data = distance_data
    dp = data["dp"]
    video_id = data["videos"][1]
    with dp.Session.begin() as session:
        session.query(DistanceReviewTask).filter_by(video_id=video_id).delete()
    app = create_app(dp, None, "alice", tmp_path)
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50000))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        await client.post("/api/auth/register", json={"display_name": "Alice"})
        listing = await client.get("/api/tasks", params={"project": data["project"].id})
        assert listing.status_code == 200
        before_count = len(listing.json())
        with dp.Session() as session:
            assert session.query(DistanceReviewTask).filter_by(video_id=video_id).count() == 0
        prepared = await client.post("/api/tasks/prepare", params={"project": data["project"].id})
        assert prepared.status_code == 200, prepared.text
        listing = await client.get("/api/tasks", params={"project": data["project"].id})
        assert len(listing.json()) == before_count + 1


@pytest.mark.asyncio
async def test_task_edits_revision_correction_skip_apply_to_end_and_completion(
    distance_data, tmp_path
):
    data = distance_data
    dp = data["dp"]
    dp.verify_distance_recording_time(data["videos"][0], datetime(2024, 1, 1), "alice")
    app = create_app(dp, None, "alice", tmp_path)
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50000))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        registered = await client.post("/api/auth/register", json={"display_name": "Alice"})
        assert registered.status_code == 200, registered.text
        task_id = data["individual"]["task_id"]
        url = f"/api/tasks/{task_id}"
        state = (await client.get(url)).json()
        individual = data["individual"]["id"]
        stale = await client.post(url, json={"kind": "finish", "revision": "stale"})
        assert stale.status_code == 409

        edit = {
            "kind": "sample",
            "revision": state["revision"],
            "individual_id": individual,
            "offset_ms": 0,
            "zero_distance": True,
            "behavior_ids": [data["behavior_id"]],
        }
        saved = await client.post(url, json=edit)
        assert saved.status_code == 200
        assert any(
            row["offset_ms"] == 0 and row["distance_m"] == 0 for row in saved.json()["samples"]
        )

        edit = {
            "kind": "sample",
            "revision": saved.json()["revision"],
            "individual_id": individual,
            "offset_ms": 2000,
            "skip_reason": "individual absent",
        }
        skipped = await client.post(url, json=edit)
        assert skipped.status_code == 200
        assert any(
            row["offset_ms"] == 2000 and row["skip_reason"] == "individual absent"
            for row in skipped.json()["samples"]
        )

        edit = {
            "kind": "apply-to-end",
            "revision": skipped.json()["revision"],
            "individual_id": individual,
            "offset_ms": 4000,
            "zero_distance": True,
        }
        applied = await client.post(url, json=edit)
        assert applied.status_code == 200, applied.text
        assert any(row["offset_ms"] == 4000 for row in applied.json()["samples"])
        finished = await client.post(
            url, json={"kind": "finish", "revision": applied.json()["revision"]}
        )
        assert finished.status_code == 200, finished.text
        assert finished.json()["status"] == "completed"
