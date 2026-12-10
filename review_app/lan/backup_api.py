"""Shared browser backup inventory and restore handlers."""

import tempfile
from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

from review_app.backend.db.backup import list_backups
from review_app.backend.db.migrations import MIGRATIONS


class BackupRestore(BaseModel):
    name: str = Field(min_length=1, max_length=255)


def build_backup_router(
    get_backup_dir: Callable[[], Path],
    restore_backup: Callable[[Path], None],
    authorize: Callable[[Request], object],
) -> APIRouter:
    router = APIRouter()

    def restore(path: Path):
        try:
            restore_backup(path)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(400, f"Restore failed: {exc}") from exc
        return {"ok": True}

    @router.get("/backups")
    def backups(request: Request):
        authorize(request)
        return [
            {
                "name": row["path"].name,
                "size_mb": row["size_mb"],
                "timestamp": row["timestamp"].isoformat(),
                "schema_version": row.get("schema_version"),
                "compatible": row.get("schema_version") is None
                or row["schema_version"] <= len(MIGRATIONS),
            }
            for row in list_backups(get_backup_dir())
        ]

    @router.post("/restore")
    def restore_local(payload: BackupRestore, request: Request):
        authorize(request)
        candidate = next(
            (
                row["path"]
                for row in list_backups(get_backup_dir())
                if row["path"].name == payload.name
            ),
            None,
        )
        if candidate is None:
            raise HTTPException(404, "Backup not found")
        return restore(candidate)

    @router.post("/restore-upload")
    def restore_upload(request: Request, file: UploadFile):
        authorize(request)
        with tempfile.TemporaryDirectory(prefix="review-restore-") as temp_dir:
            path = Path(temp_dir) / "uploaded.db"
            total = 0
            with path.open("wb") as output:
                while chunk := file.file.read(1024 * 1024):
                    total += len(chunk)
                    if total > 4 * 1024 * 1024 * 1024:
                        raise HTTPException(413, "Backup file exceeds the 4 GB limit")
                    output.write(chunk)
            return restore(path)

    return router
