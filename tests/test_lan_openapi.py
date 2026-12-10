from review_app.lan.server import create_app


def test_openapi_documents_cookie_auth_and_review_errors(populated_provider, tmp_path):
    provider, _ = populated_provider
    shared = create_app(provider, None, None, tmp_path, shared=True).openapi()
    standalone = create_app(provider, None, None, tmp_path).openapi()

    for schema in (shared, standalone):
        scheme = schema["components"]["securitySchemes"]["ReviewSession"]
        assert scheme == {"type": "apiKey", "in": "cookie", "name": "review_session"}
        paths = schema["paths"]
        assert "security" not in paths["/api/auth/mode"]["get"]
        assert "401" not in paths["/api/auth/mode"]["get"]["responses"]
        login = paths["/api/auth/login"]["post"]
        assert "security" not in login
        assert "401" in login["responses"]  # Bad credentials, not a missing session.
        assert "403" in login["responses"]  # Origin checking also applies to public writes.

        tasks = paths["/api/tasks"]["get"]
        assert tasks["security"] == [{"ReviewSession": []}]
        assert "401" in tasks["responses"]
        validation = tasks["responses"]["422"]["content"]["application/json"]["schema"]["oneOf"]
        assert {"$ref": "#/components/schemas/HTTPValidationError"} in validation
        assert any(
            shape.get("properties", {}).get("detail") == {"type": "string"} for shape in validation
        )
        assert "409" in paths["/api/tasks/{task_id}"]["post"]["responses"]

    species_path = "/api/species-review/videos/{video_id}"
    assert "409" in shared["paths"][species_path]["post"]["responses"]
    assert "409" not in standalone["paths"][species_path]["post"]["responses"]
    assert "403" in standalone["paths"]["/api/auth/mode"]["get"]["responses"]
    assert "403" not in shared["paths"]["/api/auth/mode"]["get"]["responses"]
