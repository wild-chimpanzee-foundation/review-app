from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from review_app.backend.db.backup import create_backup, list_backups
from review_app.backend.provider.local_data_provider import LocalDataProvider
from review_app.lan.recovery import create_recovery_app
from review_app.lan.server import create_app

RECOVERY_HEADERS = {"X-Review-Recovery": "1"}


@pytest.mark.parametrize("operation", ["restore", "restore-upload", "reset"])
def test_desktop_recovery_preserves_broken_database_and_resumes(tmp_path, operation):
    workspace = tmp_path / "workspace"
    original = LocalDataProvider(data_dir=workspace)
    original.add_annotator("Original Author")
    database = original.db_path
    backup = create_backup(db_path=database, backup_dir=workspace / "backups", compress="sync")
    original.engine.dispose()
    broken_contents = b"corrupt database"
    database.write_bytes(broken_contents)

    frontend = tmp_path / "frontend"
    frontend.mkdir()
    (frontend / "assets").mkdir()
    (frontend / "index.html").write_text("Workspace")
    (frontend / "recovery.html").write_text("Recovery")

    def resume(provider: LocalDataProvider):
        return create_app(provider, None, "Original Author", frontend)

    client = TestClient(
        create_recovery_app(workspace, frontend, resume),
        base_url="http://localhost",
        client=("127.0.0.1", 50000),
    )
    assert client.get("/").text == "Recovery"
    assert client.get("/api/settings/backups").json()[0]["name"] == backup.name
    assert client.post("/api/recovery/reset").status_code == 403
    failed = client.post(
        "/api/settings/restore-upload",
        files={"file": ("bad.db", broken_contents)},
        headers=RECOVERY_HEADERS,
    )
    assert failed.status_code == 400
    assert database.read_bytes() == broken_contents

    if operation == "restore":
        result = client.post(
            "/api/settings/restore", json={"name": backup.name}, headers=RECOVERY_HEADERS
        )
    elif operation == "restore-upload":
        result = client.post(
            "/api/settings/restore-upload",
            files={"file": (backup.name, backup.read_bytes())},
            headers=RECOVERY_HEADERS,
        )
    else:
        result = client.post("/api/recovery/reset", headers=RECOVERY_HEADERS)

    assert result.status_code == 200, result.text
    assert client.get("/db-error").text == "Workspace"
    assert any(
        Path(row["path"]).read_bytes() == broken_contents
        for row in list_backups(workspace / "backups")
    )
    recovered = LocalDataProvider(data_dir=workspace)
    try:
        assert recovered.get_all_annotators() == (
            [] if operation == "reset" else ["Original Author"]
        )
    finally:
        recovered.engine.dispose()
