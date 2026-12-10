import httpx
import pytest
from review_app.backend.db.models import AnnotatorProjectAccess
from review_app.lan.server import create_app


@pytest.mark.asyncio
async def test_shared_auth_over_http(populated_provider, tmp_path):
    provider, _ = populated_provider
    granted = provider.create_project("Granted", "").id
    other = provider.create_project("Other", "").id
    (tmp_path / "index.html").write_text("Workspace")
    app = create_app(provider, None, None, tmp_path, shared=True)
    transport = httpx.ASGITransport(app=app, client=("192.168.10.2", 50000))
    async with httpx.AsyncClient(transport=transport, base_url="http://192.168.10.1") as client:
        health = await client.get("/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok"}
        for route in ("/overview", "/settings", "/distance-review", "/distribution"):
            assert (await client.get(route)).text == "Workspace"
        assert (await client.get("/api/auth/me")).status_code == 401
        credentials = {"username": "reviewer", "password": "lan-test-password"}
        registered = await client.post(
            "/api/auth/register",
            json={"display_name": "Reviewer", "password": credentials["password"]},
        )
        assert registered.status_code == 200
        assert (await client.get("/api/auth/me")).json()["role"] == "annotator"
        assert (await client.get("/api/catalog")).json()["projects"] == []

        client.cookies.clear()
        login = await client.post("/api/auth/login", json=credentials)
        assert login.status_code == 200
        assert "HttpOnly" in login.headers["set-cookie"]
        assert "SameSite=lax" in login.headers["set-cookie"]
        assert (await client.get("/api/auth/me")).json()["username"] == "reviewer"

        with provider.Session.begin() as session:
            session.add(
                AnnotatorProjectAccess(annotator_name=login.json()["id"], project_id=granted)
            )
        catalog = (await client.get("/api/catalog")).json()
        assert {project["id"] for project in catalog["projects"]} == {granted}
        missing_project = await client.get("/api/tasks")
        assert missing_project.status_code == 422
        assert missing_project.json() == {"detail": "Select a project"}
        invalid_edit = await client.post("/api/tasks/not-used", json={})
        assert invalid_edit.status_code == 422
        assert isinstance(invalid_edit.json()["detail"], list)
        assert (await client.get("/api/tasks", params={"project": granted})).status_code == 200
        assert (await client.get("/api/tasks", params={"project": other})).status_code == 404
        assert (
            await client.get("/api/overview", params={"project_id": granted})
        ).status_code == 200
        assert (
            await client.get(f"/api/overview/{granted}/export?format=manual")
        ).status_code == 403
        assert (await client.get(f"/api/overview/{other}/export?format=manual")).status_code == 404
        assert (await client.get("/api/admin/accounts")).status_code == 403
