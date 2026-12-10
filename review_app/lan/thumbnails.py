"""Serve a cached video thumbnail after the caller authorizes the media."""

import hashlib
import uuid
from pathlib import Path
from urllib.parse import quote, urlencode

from fastapi import HTTPException
from fastapi.responses import FileResponse

from review_app.backend.utils import generate_thumbnail


def deployment_thumbnail_url(project_id: str, deployment_id: str | None) -> str:
    query = urlencode({"deployment_id": deployment_id or ""})
    return f"/api/overview/{quote(project_id, safe='')}/deployment-thumbnail?{query}"


def video_thumbnail(path: Path, folder: Path) -> FileResponse:
    try:
        modified = path.stat().st_mtime_ns
    except FileNotFoundError as exc:
        raise HTTPException(404, "Preview unavailable") from exc
    key = hashlib.sha256(f"{path.resolve()}:{modified}".encode()).hexdigest()
    image = folder / f"{key}.jpg"
    if not image.is_file():
        temporary = folder / f".{key}-{uuid.uuid4().hex}.jpg"
        try:
            if not generate_thumbnail(path, temporary):
                raise HTTPException(404, "Preview unavailable")
            temporary.replace(image)
        finally:
            temporary.unlink(missing_ok=True)
    return FileResponse(image, headers={"Cache-Control": "private, max-age=3600"})
