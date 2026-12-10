from fastapi import FastAPI
from review_app.lan.metadata_import_api import build_metadata_import_router
from review_app.lan.model_import_api import build_model_import_router
from review_app.lan.overview_api import build_overview_router
from review_app.lan.settings_api import build_settings_router
from review_app.lan.species_video_export_api import build_species_video_export_router


def test_download_routes_declare_actual_openapi_media_types():
    app = FastAPI()

    def provider():
        return None

    app.include_router(build_overview_router(provider, shared=False))
    app.include_router(build_metadata_import_router(provider, shared=False))
    app.include_router(build_model_import_router(provider, shared=False))
    app.include_router(build_settings_router(provider, lambda _: None, shared=False))
    app.include_router(build_species_video_export_router(provider, shared=False))
    paths = app.openapi()["paths"]

    expected = {
        ("/api/overview/{project_id}/export", "get"): "text/csv",
        ("/api/overview/{project_id}/assignments/packages", "post"): "application/zip",
        (
            "/api/overview/{project_id}/assignments/{assignment_id}/package",
            "get",
        ): "application/zip",
        ("/api/overview/{project_id}/distance-export", "post"): "text/tab-separated-values",
        ("/api/overview/{project_id}/deployment-thumbnail", "get"): "image/jpeg",
        ("/api/overview/{project_id}/assignment-return", "get"): "application/zip",
        ("/api/metadata-import/template", "get"): "text/csv",
        ("/api/model-import/template", "get"): "text/csv",
        ("/api/settings/backup", "post"): "application/octet-stream",
        ("/api/settings/log", "get"): "text/plain",
        ("/api/overview/{project_id}/species-video-export", "post"): "application/zip",
    }

    for (path, method), media_type in expected.items():
        response = paths[path][method]["responses"]["200"]
        assert set(response["content"]) == {media_type}
        assert response["content"][media_type]["schema"] == {
            "type": "string",
            "format": "binary",
        }

    for path, method in (
        ("/api/overview/{project_id}/export", "get"),
        ("/api/overview/{project_id}/assignments/packages", "post"),
        ("/api/overview/{project_id}/assignments/{assignment_id}/package", "get"),
        ("/api/overview/{project_id}/distance-export", "post"),
        ("/api/overview/{project_id}/assignment-return", "get"),
        ("/api/metadata-import/template", "get"),
        ("/api/model-import/template", "get"),
        ("/api/settings/backup", "post"),
        ("/api/settings/log", "get"),
    ):
        assert "Content-Disposition" in paths[path][method]["responses"]["200"]["headers"]

    thumbnail = paths["/api/overview/{project_id}/deployment-thumbnail"]["get"]
    assert "Cache-Control" in thumbnail["responses"]["200"]["headers"]
    footage = paths["/api/overview/{project_id}/species-video-export"]["post"]
    assert {"X-Copied-Count", "X-Missing-Count"} <= set(footage["responses"]["200"]["headers"])
