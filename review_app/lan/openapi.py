"""OpenAPI declarations for behavior implemented in LAN middleware."""

from typing import Any

from fastapi import FastAPI

DETAIL_SCHEMA = {
    "type": "object",
    "required": ["detail"],
    "properties": {"detail": {"type": "string"}},
}


def detail_response(description: str) -> dict[str, Any]:
    return {
        "description": description,
        "content": {"application/json": {"schema": DETAIL_SCHEMA}},
    }


def describe_api_middleware(
    app: FastAPI,
    *,
    session_cookie: str,
    public_paths: frozenset[str],
    shared: bool,
) -> None:
    """Keep the docs aligned with middleware without changing request handling."""
    generate_openapi = app.openapi
    scheme = "ReviewSession"

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is not None:
            return app.openapi_schema
        schema = generate_openapi()
        schema.setdefault("components", {}).setdefault("securitySchemes", {})[scheme] = {
            "type": "apiKey",
            "in": "cookie",
            "name": session_cookie,
        }
        for path, path_item in schema.get("paths", {}).items():
            if not path.startswith("/api/"):
                continue
            for method, operation in path_item.items():
                if method not in {"get", "head", "post", "put", "patch", "delete", "options"}:
                    continue
                responses = operation["responses"]
                if path not in public_paths:
                    operation["security"] = [{scheme: []}]
                    responses.setdefault("401", detail_response("Sign in required."))
                origin_checked = method not in {"get", "head", "options"}
                if not shared or origin_checked:
                    reasons = []
                    if not shared:
                        reasons.append("Request is not from loopback.")
                    if origin_checked:
                        reasons.append("Cross-origin write request rejected.")
                    responses.setdefault("403", detail_response(" ".join(reasons)))
                validation = responses.get("422")
                if validation is not None:
                    body = validation.get("content", {}).get("application/json", {})
                    if body.get("schema") == {"$ref": "#/components/schemas/HTTPValidationError"}:
                        body["schema"] = {"oneOf": [body["schema"], DETAIL_SCHEMA]}
                        validation["description"] = (
                            "Request validation errors, or an application rejection where applicable."
                        )
        return schema

    app.openapi = openapi
