"""Loopback database recovery for the standalone launcher."""

import logging
import tempfile
from collections.abc import Callable
from pathlib import Path
from threading import Lock

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

from review_app.app.config import DEFAULT_DB_FILENAME
from review_app.backend.db.backup import recover_interrupted_restore
from review_app.backend.provider.local_data_provider import (
    LocalDataProvider,
    restore_local_database,
)
from review_app.lan.backup_api import build_backup_router

logger = logging.getLogger(__name__)


def create_recovery_app(
    workspace: Path,
    frontend: Path,
    resume: Callable[[LocalDataProvider], ASGIApp],
    *,
    lifespan=None,
) -> ASGIApp:
    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    live_app: ASGIApp | None = None
    lock = Lock()

    def authorize(request: Request) -> None:
        # A cross-origin form cannot set this header and the server allows no CORS.
        if request.method != "GET" and request.headers.get("x-review-recovery") != "1":
            raise HTTPException(403, "Use the database recovery page to restore a backup.")

    def restore(path: Path) -> None:
        nonlocal live_app
        with lock:
            if live_app is not None:
                raise HTTPException(409, "The database has already recovered. Reload the page.")
            database = workspace / DEFAULT_DB_FILENAME
            recover_interrupted_restore(db_path=database)
            try:
                provider = restore_local_database(path, data_dir=workspace)
                try:
                    live_app = resume(provider)
                except Exception:
                    provider.engine.dispose()
                    raise
            except Exception:
                logger.exception("Standalone database recovery failed")
                raise

    router = build_backup_router(lambda: workspace / "backups", restore, authorize)
    app.include_router(router, prefix="/api/settings")

    @app.post("/api/recovery/reset")
    def reset(request: Request):
        authorize(request)
        # Install a validated empty Review App database through the same staged
        # restore as an existing backup, preserving the old database on success.
        with tempfile.TemporaryDirectory(prefix="review-recovery-") as directory:
            empty = LocalDataProvider(data_dir=Path(directory))
            empty.engine.dispose()
            try:
                restore(empty.db_path)
            except HTTPException:
                raise
            except Exception as exc:
                raise HTTPException(400, f"Could not start fresh: {exc}") from exc
        return {"ok": True}

    @app.get("/")
    def redirect_to_recovery():
        return RedirectResponse("/db-error")

    @app.get("/db-error")
    def recovery_page():
        return FileResponse(frontend / "recovery.html")

    app.mount("/assets", StaticFiles(directory=frontend / "assets"), name="recovery-assets")

    async def dispatch(scope: Scope, receive: Receive, send: Send) -> None:
        if live_app is not None and scope["type"] == "http":
            await live_app(scope, receive, send)
        else:
            await app(scope, receive, send)

    return TrustedHostMiddleware(dispatch, allowed_hosts=["127.0.0.1", "localhost"])
