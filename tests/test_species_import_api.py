import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from review_app.backend.db.models import IndividualObservation, Video
from review_app.lan import access, species_import_api


@pytest.mark.parametrize("shared", [False, True])
def test_species_import_preserves_author_and_supports_native_csv(
    provider_with_project, monkeypatch, shared
):
    provider, project, _ = provider_with_project
    video_id = provider.get_video_queue({}, active_project_id=project.id)[0]
    with provider.Session() as session:
        path = session.get(Video, video_id).video_path
    app = FastAPI()
    role = "annotator"

    @app.middleware("http")
    async def set_account(request, call_next):
        request.state.account = type("Account", (), {"role": role})()
        return await call_next(request)

    monkeypatch.setattr(access, "account_projects", lambda *_: {project.id})
    app.include_router(
        species_import_api.build_species_import_router(lambda: provider, shared=shared)
    )
    client = TestClient(app)
    url = f"/api/species-import/{project.id}"

    def post(action, *, csv, **options):
        return client.post(
            f"{url}/{action}",
            files={"file": ("annotations.csv", csv, "text/csv")},
            data={"options": json.dumps(options)},
        )

    external = f"Path,Species,Observer,Kind,Number\n{path},External deer,author,Video,2\n"
    if shared:
        assert post("inspect", csv=external).status_code == 403
        assert post("apply", csv=external).status_code == 403
        role = "admin"

    assert post("inspect", csv=external).json()["standard"] is False
    options = {
        "path_col": "Path",
        "species_col": "Species",
        "observer_col": "Observer",
        "count_col": "Number",
        "data_type_col": "Kind",
        "data_type_val": "Video",
    }
    preview = post("preview", csv=external, **options).json()
    assert preview["matched"] == 1
    assert preview["data_type_values"] == ["Video"]
    assert preview["unknown_species"] == ["External deer"]
    with provider.Session() as session:
        assert session.query(IndividualObservation).count() == 0
    options["species_mappings"] = {"External deer": "deer"}
    assert post("preview", csv=external, **options).json()["unknown_species"] == []
    outcome = post("apply", csv=external, **options).json()
    assert outcome["imported"] == 1
    assert outcome["skipped_observations"] == 0
    with provider.Session() as session:
        row = session.query(IndividualObservation).filter_by(video_id=video_id).one()
        assert (row.labeled_by, row.count) == ("author", 2)

    native = provider.export_annotations_csv(project.id)
    assert post("inspect", csv=native.to_csv(index=False)).json()["standard"]
    native.loc[native["video_path"] == path, "count"] = 4
    native.loc[native["video_path"] == path, "labeled_at"] = "2024-06-01T08:30:00"
    csv = native.to_csv(index=False)
    preview = post("preview", csv=csv, mode="append").json()
    assert preview["obs_to_change"] == 1
    assert post("apply", csv=csv, mode="append").status_code == 200
    with provider.Session() as session:
        row = session.query(IndividualObservation).filter_by(video_id=video_id).one()
        assert (row.labeled_by, row.count) == ("author", 4)
        assert row.labeled_at.year == 2024

    native.loc[native["video_path"] == path, "is_blank"] = 1
    csv = native.to_csv(index=False)
    assert post("preview", csv=csv, mode="append").json()["blanks_blocked_by_observations"] == 1
    replacement = post("preview", csv=csv, mode="override").json()
    assert replacement["obs_to_delete"] == replacement["blanks_to_set"] == 1
    assert post("apply", csv=csv, mode="override").status_code == 200
    with provider.Session() as session:
        assert session.query(IndividualObservation).filter_by(video_id=video_id).count() == 0
