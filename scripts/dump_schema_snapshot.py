"""Print the schema of a fresh database using the current models and migrations.

Save the output separately from the published v22 upgrade fixture:

    uv run python scripts/dump_schema_snapshot.py > /tmp/current-schema.sql
"""

from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path

from review_app.backend.db.migrations import MIGRATIONS, run_migrations
from review_app.backend.db.models import Base
from sqlalchemy import create_engine


def main() -> None:
    with tempfile.TemporaryDirectory() as td:
        db_path = Path(td) / "snapshot.db"
        engine = create_engine(f"sqlite:///{db_path}")
        Base.metadata.create_all(engine)
        run_migrations(engine)
        engine.dispose()

        con = sqlite3.connect(db_path)
        try:
            rows = con.execute(
                "SELECT sql FROM sqlite_master"
                " WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%'"
                " ORDER BY type DESC, name"
            ).fetchall()
        finally:
            con.close()

    statements = [
        "\n".join(line.rstrip() for line in row[0].strip().splitlines()) + ";" for row in rows
    ]
    statements.append(f"INSERT INTO _schema_version VALUES ({len(MIGRATIONS)});")
    header = (
        "-- Generated from models.py create_all() at schema version "
        f"{len(MIGRATIONS)}.\n"
        "-- Regenerate with: uv run python scripts/dump_schema_snapshot.py\n\n"
    )
    print(header + "\n\n".join(statements))


if __name__ == "__main__":
    main()
