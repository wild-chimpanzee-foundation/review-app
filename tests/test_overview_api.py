from fastapi import FastAPI
from fastapi.testclient import TestClient
from review_app.lan import access
from review_app.lan.overview_api import build_overview_router


def test_project_csv_exports_use_provider_exports(populated_provider):
    provider, _ = populated_provider
    project_id = provider.create_project("Test Project", "").id
    app = FastAPI()
    app.include_router(build_overview_router(lambda: provider, shared=False))
    client = TestClient(app)

    manual = client.get(f"/api/overview/{project_id}/export?format=manual")
    ai = client.get(f"/api/overview/{project_id}/export?format=ai")

    assert manual.status_code == 200
    assert manual.headers["content-type"].startswith("text/csv")
    assert "annotations_" in manual.headers["content-disposition"]
    assert "video_path" in manual.text
    assert ai.status_code == 200
    assert "ai_annotations_" in ai.headers["content-disposition"]
    assert "model_name" in ai.text


def test_project_csv_export_rejects_unknown_project(populated_provider):
    provider, _ = populated_provider
    app = FastAPI()
    app.include_router(build_overview_router(lambda: provider, shared=False))

    response = TestClient(app).get("/api/overview/not-a-project/export?format=manual")

    assert response.status_code == 404


def test_shared_csv_export_is_admin_only(populated_provider, monkeypatch):
    provider, _ = populated_provider
    project_id = provider.create_project("Test Project", "").id
    monkeypatch.setattr(access, "account_projects", lambda _session, _account: {project_id})
    app = FastAPI()
    role = "annotator"

    @app.middleware("http")
    async def set_account(request, call_next):
        request.state.account = type("Account", (), {"role": role, "name": "reviewer"})()
        return await call_next(request)

    app.include_router(build_overview_router(lambda: provider, shared=True))
    client = TestClient(app)
    url = f"/api/overview/{project_id}/export?format=manual"
    assert client.get(url).status_code == 403

    role = "admin"
    assert client.get(url).status_code == 200


def test_assignment_summary_empty_and_shared_admin_gate(populated_provider, monkeypatch):
    provider, _ = populated_provider
    project_id = provider.create_project("Assignments", "").id
    monkeypatch.setattr(access, "account_projects", lambda *_: {project_id})
    app = FastAPI()
    role = "annotator"

    @app.middleware("http")
    async def set_account(request, call_next):
        request.state.account = type("Account", (), {"role": role})()
        return await call_next(request)

    app.include_router(build_overview_router(lambda: provider, shared=True))
    client = TestClient(app)
    url = f"/api/overview/{project_id}/assignments"
    assert client.get(url).status_code == 403
    role = "admin"
    response = client.get(url)
    assert response.status_code == 200
    assert response.json() == []


def test_assignment_package_download_is_scoped_admin_only(provider_with_project, monkeypatch):
    from review_app.backend.annotation_package.scope import AssignmentRequest

    provider, project, _ = provider_with_project
    video_ids = tuple(provider.get_assignment_video_ids(project.id)[:1])
    prepared = provider.prepare_assignment(project.id, AssignmentRequest("remote", video_ids))
    expected = provider.export_assignment(prepared.id)
    monkeypatch.setattr(access, "account_projects", lambda *_: {project.id})
    app = FastAPI()
    role = "annotator"

    @app.middleware("http")
    async def set_account(request, call_next):
        request.state.account = type("Account", (), {"role": role})()
        return await call_next(request)

    app.include_router(build_overview_router(lambda: provider, shared=True))
    client = TestClient(app)
    url = f"/api/overview/{project.id}/assignments/{prepared.id}/package"
    assert client.get(url).status_code == 403
    role = "admin"
    response = client.get(url)
    assert response.status_code == 200
    assert response.content == expected
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"].endswith('.zip"')
    assert client.get(f"/api/overview/{project.id}/assignments/missing/package").status_code == 404


def test_assignment_return_preview_and_accept_routes(provider_with_project):
    from review_app.backend.annotation_package.scope import AssignmentRequest

    provider, project, root = provider_with_project
    video_id = provider.get_assignment_video_ids(project.id)[0]
    prepared = provider.prepare_assignment(project.id, AssignmentRequest("remote", (video_id,)))
    opened = provider.open_assignment(
        provider.export_assignment(prepared.id), "local", {root.id: root.path}
    )
    local_video = provider.get_assignment_video_ids(opened.project_id)[0]
    provider.update_manual_review(
        local_video, [{"species": "deer", "count": 2}], active_project_id=opened.project_id
    )
    returned = provider.export_assignment_return(opened.project_id)
    app = FastAPI()
    app.include_router(build_overview_router(lambda: provider, shared=False))
    client = TestClient(app)
    url = f"/api/overview/{project.id}/assignments/return"
    files = {"file": ("return.zip", returned, "application/zip")}
    preview = client.post(f"{url}/preview", files=files, data={"policy": "use_imported"})
    assert preview.status_code == 200
    data = preview.json()
    assert data["recipient"] == "remote"
    accepted = client.post(
        f"{url}/accept",
        files=files,
        data={"policy": "use_imported", "preview_token": data["token"]},
    )
    assert accepted.status_code == 200
