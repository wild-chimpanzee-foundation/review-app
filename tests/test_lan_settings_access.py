from fastapi import FastAPI
from fastapi.testclient import TestClient
from review_app.backend.db.models import AnnotatorProjectAccess
from review_app.lan.accounts import register_account
from review_app.lan.settings_api import build_settings_router


def test_shared_non_admin_settings_hide_global_annotators(populated_provider):
    provider, _ = populated_provider
    project_id = provider.create_project("Granted Project", "").id
    with provider.Session.begin() as session:
        reviewer = register_account(
            session, display_name="Reviewer", password=None, require_password=False
        )
        session.flush()
        session.add(AnnotatorProjectAccess(annotator_name=reviewer.name, project_id=project_id))
    app = FastAPI()
    role = "annotator"

    @app.middleware("http")
    async def set_account(request, call_next):
        request.state.account = type("Account", (), {"role": role, "name": "reviewer"})()
        return await call_next(request)

    app.include_router(
        build_settings_router(lambda: provider, lambda _provider: None, shared=True)
    )
    client = TestClient(app)

    for params in ({}, {"project_id": project_id}):
        response = client.get("/api/settings", params=params)
        assert response.status_code == 200
        assert response.json()["annotators"] == []

    role = "admin"
    assert client.get("/api/settings").json()["annotators"] == []

    standalone = FastAPI()
    standalone.include_router(
        build_settings_router(lambda: provider, lambda _provider: None, shared=False)
    )
    standalone_annotators = TestClient(standalone).get("/api/settings").json()["annotators"]
    assert {row["username"] for row in standalone_annotators} == {"reviewer"}
