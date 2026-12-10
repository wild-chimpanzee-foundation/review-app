from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from review_app.lan.species_review_api import QueueRequest, build_species_review_router


def test_queue_rejects_non_list_assigned_to_filter():
    with pytest.raises(ValidationError):
        QueueRequest(project_id="project", filters={"selected_assigned_to": "reviewer-id"})


def test_species_review_openapi_describes_typed_successes_and_media():
    app = FastAPI()
    app.include_router(build_species_review_router(lambda: None, shared=True, annotator=None))
    schema = app.openapi()
    paths = schema["paths"]

    queue = paths["/api/species-review/queue"]["post"]
    queue_request = schema["components"]["schemas"]["QueueRequest"]
    filters = schema["components"]["schemas"]["QueueFilters"]
    assert queue["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].endswith(
        "SpeciesQueueResponse"
    )
    assigned_to_schema = filters["properties"]["selected_assigned_to"]["anyOf"][0]
    assert assigned_to_schema["items"]["type"] == "string"
    assert filters["additionalProperties"] is True
    assert "project_id" in queue_request["required"]

    media = paths["/api/species-review/videos/{video_id}/media"]["get"]
    assert "video/*" in media["responses"]["200"]["content"]
    svg = paths["/api/species-review/inat-logo.svg"]["get"]
    assert "image/svg+xml" in svg["responses"]["200"]["content"]

    detail_schema = schema["components"]["schemas"]["VideoDetailResponse"]
    revision_description = detail_schema["properties"]["review_revision"]["description"]
    assert "shared mode" in revision_description
    assert "standalone" in revision_description
    save = paths["/api/species-review/videos/{video_id}"]["post"]
    assert "409" in save["responses"]


def test_species_review_serializes_existing_video(provider_with_project):
    provider, project, _directory = provider_with_project
    app = FastAPI()
    app.include_router(build_species_review_router(lambda: provider, shared=False, annotator=None))
    with TestClient(app) as client:
        params = {"project_id": project.id}
        assert client.get("/api/species-review/catalog", params=params).status_code == 200
        queue_url = "/api/species-review/queue"
        invalid = client.post(queue_url, json={**params, "filters": {"selected_assigned_to": "a"}})
        assert invalid.status_code == 422
        valid = client.post(queue_url, json=params)
        video_id = valid.json()["items"][0]["id"]
        detail = client.get(f"/api/species-review/videos/{video_id}", params=params)
        assert detail.status_code == 200
        assert detail.json()["review_revision"]
        assert detail.json()["review_later"] is None
        assert detail.json()["manual_selections"] == []
