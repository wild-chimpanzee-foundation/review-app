"""Launch the browser desktop preview in a standalone workspace."""

import argparse
import asyncio
import logging
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import webbrowser
from contextlib import asynccontextmanager, closing
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import Thread

import uvicorn
from filelock import FileLock, Timeout

from review_app.app.config import DEFAULT_DB_FILENAME, get_app_dir, get_user_data_dir
from review_app.backend.db.backup import (
    backup_if_stale,
    create_backup,
    read_schema_version,
    recover_interrupted_restore,
)
from review_app.backend.db.migrations import MIGRATIONS
from review_app.backend.provider.local_data_provider import LocalDataProvider
from review_app.backend.video_tools import video_tool_env
from review_app.lan.recovery import create_recovery_app
from review_app.lan.server import create_app

HOST = "127.0.0.1"
logger = logging.getLogger(__name__)


def _copy_database(source: Path, destination: Path) -> None:
    """Take a SQLite snapshot, including committed changes in the source WAL."""
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp_dir:
        snapshot = Path(temp_dir) / destination.name
        with (
            closing(sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)) as src,
            closing(sqlite3.connect(snapshot)) as dst,
        ):
            src.backup(dst)
        snapshot.replace(destination)


def _open_browser(url: str) -> None:
    try:
        # A Linux browser launched from a frozen app needs the system libraries.
        if getattr(sys, "frozen", False) and sys.platform.startswith("linux"):
            opener = shutil.which("xdg-open")
            if opener:
                subprocess.run([opener, url], env=video_tool_env(), check=True)
                return
        if webbrowser.open(url):
            return
    except (OSError, subprocess.SubprocessError, webbrowser.Error):
        logger.exception("Could not launch the browser")
    logger.info("Open %s in your browser", url)


class _DesktopServer(uvicorn.Server):
    def __init__(self, config: uvicorn.Config, *, show_browser: bool) -> None:
        super().__init__(config)
        self.show_browser = show_browser

    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await super().startup(sockets=sockets)
        if self.started:
            url = f"http://{HOST}:{self.config.port}"
            logger.info("Video Annotation Browser is running at %s", url)
            if self.show_browser:
                Thread(target=_open_browser, args=(url,), daemon=True).start()


def _serve(
    workspace: Path,
    frontend: Path,
    *,
    source: Path | None,
    annotator: str | None,
    port: int,
    show_browser: bool,
) -> None:
    database = workspace / DEFAULT_DB_FILENAME
    with FileLock(workspace / ".desktop.lock", timeout=0), socket.socket() as listener:
        if sys.platform != "win32":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((HOST, port))
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
            handlers=[
                logging.StreamHandler(),
                RotatingFileHandler(
                    workspace / "app.log",
                    maxBytes=5 * 1024 * 1024,
                    backupCount=3,
                    encoding="utf-8",
                ),
            ],
        )
        if database.is_symlink():
            raise ValueError("The workspace database must be a local file")
        if source is not None:
            if database.exists():
                raise ValueError("--source requires a workspace without a database")
            _copy_database(source, database)

        provider = None

        @asynccontextmanager
        async def lifespan(_app):
            try:
                yield
            finally:
                if provider is not None:
                    await asyncio.to_thread(backup_if_stale, reason="shutdown", data_dir=workspace)

        def activate(opened: LocalDataProvider, *, managed_lifespan=None):
            nonlocal provider
            try:
                if annotator:
                    opened.add_annotator(annotator)
                app = create_app(opened, None, annotator, frontend, lifespan=managed_lifespan)
            except Exception:
                opened.engine.dispose()
                raise
            provider = opened
            return app

        try:
            recover_interrupted_restore(db_path=database)
            if database.exists():
                version = read_schema_version(database)
                if version is not None and version < len(MIGRATIONS):
                    create_backup(
                        reason="before_upgrade",
                        compress="background",
                        db_path=database,
                        backup_dir=workspace / "backups",
                    )
            opened = LocalDataProvider(data_dir=workspace)
        except Exception:
            logger.exception("Could not open the workspace database")
            app = create_recovery_app(workspace, frontend, activate, lifespan=lifespan)
        else:
            app = activate(opened, managed_lifespan=lifespan)

        try:
            server = _DesktopServer(
                uvicorn.Config(
                    app,
                    host=HOST,
                    port=listener.getsockname()[1],
                    http="h11",
                    loop="asyncio",
                    ws="none",
                    log_config=None,
                    proxy_headers=False,
                ),
                show_browser=show_browser,
            )
            try:
                server.run(sockets=[listener])
            except KeyboardInterrupt:
                pass
            if not server.started:
                raise RuntimeError("The browser desktop server failed to start")
        finally:
            if provider is not None:
                provider.engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, help="Browser preview data directory")
    parser.add_argument(
        "--source", type=Path, help="Copy an existing SQLite database into the workspace"
    )
    parser.add_argument("--annotator", help="Optional existing local account to seed")
    parser.add_argument(
        "--port", type=int, default=8765, help="Loopback port (0 selects a free port)"
    )
    parser.add_argument(
        "--no-browser", action="store_true", help="Start without opening a browser"
    )
    args = parser.parse_args()

    legacy_data_dir = get_user_data_dir().resolve()
    workspace = (args.workspace or legacy_data_dir / "browser-preview").resolve()
    frontend = get_app_dir() / "frontend" / "dist"
    if workspace == legacy_data_dir:
        parser.error(
            "Choose a separate preview workspace and use --source to copy the desktop database"
        )
    if not all((frontend / page).is_file() for page in ("index.html", "recovery.html")):
        parser.error("Build the TypeScript frontend before launching")
    if args.source is not None and not args.source.is_file():
        parser.error("--source must point to an existing SQLite database")
    if args.annotator is not None and not args.annotator.strip():
        parser.error("--annotator must be nonempty")
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")

    try:
        workspace.mkdir(parents=True, exist_ok=True)
        _serve(
            workspace,
            frontend,
            source=args.source,
            annotator=args.annotator.strip() if args.annotator else None,
            port=args.port,
            show_browser=not args.no_browser,
        )
    except Timeout:
        logger.error("This preview workspace is already open: %s", workspace)
        return 1
    except Exception as exc:
        logger.error("Could not run the browser desktop preview in %s: %s", workspace, exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
