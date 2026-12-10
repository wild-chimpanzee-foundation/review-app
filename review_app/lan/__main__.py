"""Start the browser review app in a new, existing, or copied workspace."""

import argparse
import sqlite3
import sys
from contextlib import closing
from getpass import getpass
from pathlib import Path

import uvicorn
from sqlalchemy import select

from review_app.app.config import DEFAULT_DB_FILENAME
from review_app.backend.db.models import Annotator
from review_app.backend.provider.local_data_provider import LocalDataProvider
from review_app.lan.accounts import create_bootstrap_admin
from review_app.lan.server import create_app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--workspace",
        type=Path,
        required=True,
        help="Workspace directory: create it empty for a new database or reuse it to reopen",
    )
    parser.add_argument(
        "--source", type=Path, help="Existing database to copy into a new workspace"
    )
    parser.add_argument(
        "--task", action="append", help="Limit the queue to this Distance task ID (repeatable)"
    )
    parser.add_argument("--annotator", help="Optional existing local account to seed")
    parser.add_argument(
        "--shared", action="store_true", help="Enable shared-server sign-in and account access"
    )
    parser.add_argument("--host", help="Bind address (shared mode defaults to 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--frontend", type=Path, default=Path("frontend/dist"))
    args = parser.parse_args()
    if args.shared and args.annotator:
        parser.error("--shared and --annotator are separate launch modes")
    workspace = args.workspace.resolve()
    marker = workspace / ".distance-prototype"
    database = workspace / DEFAULT_DB_FILENAME
    if not (args.frontend / "index.html").is_file():
        parser.error("Build the frontend first or supply its build directory")
    fresh_workspace = False
    if args.source:
        if workspace.exists() or not args.source.is_file():
            parser.error("--source requires a readable database and a new workspace directory")
        workspace.mkdir(parents=True)
        with (
            closing(sqlite3.connect(args.source.resolve().as_uri() + "?mode=ro", uri=True)) as src,
            closing(sqlite3.connect(database)) as dst,
        ):
            src.backup(dst)
        marker.touch()
    elif not workspace.exists():
        workspace.mkdir(parents=True)
        fresh_workspace = True
    elif not workspace.is_dir():
        parser.error("--workspace must be a directory")
    elif marker.is_file() and database.is_file() and not database.is_symlink():
        pass
    elif not any(workspace.iterdir()):
        fresh_workspace = True
    else:
        parser.error(
            "Workspace is not initialized. Use a new or empty directory, or pass --source "
            "to copy an existing database into a new workspace."
        )
    provider = LocalDataProvider(data_dir=workspace)
    if fresh_workspace:
        marker.touch()
        print(f"Created a new empty workspace at {workspace}")
    if args.shared:
        with provider.Session() as session:
            has_admin = session.scalar(select(Annotator.name).where(Annotator.role == "admin"))
        if not has_admin:
            if not sys.stdin.isatty():
                parser.error(
                    "First shared launch needs an interactive terminal to create the first "
                    "admin account"
                )
            print(
                "Create the first admin account. The username will be generated "
                "from the display name."
            )
            display_name = input("First admin display name: ").strip()
            password = getpass("First admin password (at least 4 characters): ")
            confirmation = getpass("Confirm password: ")
            if password != confirmation:
                parser.error("Passwords do not match")
            try:
                with provider.Session.begin() as session:
                    admin = create_bootstrap_admin(session, display_name, password)
                    admin_username = admin.username
                print(f"First admin username: {admin_username}")
            except ValueError as exc:
                parser.error(str(exc))
    uvicorn.run(
        create_app(
            provider,
            set(args.task) if args.task else None,
            args.annotator,
            args.frontend,
            shared=args.shared,
        ),
        host=args.host or ("0.0.0.0" if args.shared else "127.0.0.1"),
        port=args.port,
        proxy_headers=True,
        forwarded_allow_ips="127.0.0.1,::1" if args.shared else "",
    )


if __name__ == "__main__":
    main()
