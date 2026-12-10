from pathlib import Path

from review_app.lan.server import create_app


def test_distance_routes_publish_response_schemas(distance_data, tmp_path):
    provider = distance_data["dp"]
    task_id = distance_data["individual"]["task_id"]
    app = create_app(provider, {task_id}, "alice", Path(tmp_path))

    schema = app.openapi()
    paths = schema["paths"]
    assert paths["/api/catalog"]["get"]["responses"]["200"]["content"]["application/json"][
        "schema"
    ]["$ref"].endswith("CatalogResponse")
    assert paths["/api/tasks"]["get"]["responses"]["200"]["content"]["application/json"]["schema"][
        "items"
    ]["$ref"].endswith("TaskSummary")
    assert "project query parameter is required" in paths["/api/tasks"]["get"]["description"]
    assert paths["/api/tasks/{task_id}"]["get"]["responses"]["200"]["content"]["application/json"][
        "schema"
    ]["$ref"].endswith("DistanceTaskDetail")
    assert paths["/api/tasks/{task_id}"]["post"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"]["$ref"].endswith("DistanceTaskDetail")
    assert paths["/api/distance-target-species"]["get"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"]["items"]["$ref"].endswith("TargetSpecies")
    assert paths["/api/tasks/{task_id}/media/{media_id}/info"]["get"]["responses"]["200"][
        "content"
    ]["application/json"]["schema"]["$ref"].endswith("MediaInfo")
    assert paths["/api/tasks/{task_id}/media/{media_id}/convert"]["post"]["responses"]["200"][
        "content"
    ]["application/json"]["schema"]["$ref"].endswith("ConversionResult")
    media_responses = paths["/api/tasks/{task_id}/media/{media_id}"]["get"]["responses"]
    assert media_responses["200"]["content"]["video/*"]["schema"]["format"] == "binary"
    assert "multipart/byteranges" in media_responses["206"]["content"]
    thumbnail_responses = paths["/api/tasks/{task_id}/media/{media_id}/thumbnail"]["get"][
        "responses"
    ]
    assert "image/jpeg" in thumbnail_responses["200"]["content"]
