import sqlite3
from contextlib import closing

from review_app.lan.desktop import _copy_database


def test_desktop_copy_includes_wal_and_keeps_source_independent(tmp_path):
    source = tmp_path / "source.db"
    destination = tmp_path / "preview.db"
    with closing(sqlite3.connect(source)) as live:
        assert live.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        live.execute("CREATE TABLE edits (value TEXT)")
        live.execute("INSERT INTO edits VALUES ('committed')")
        live.commit()
        live.execute("INSERT INTO edits VALUES ('uncommitted')")

        _copy_database(source, destination)

        with closing(sqlite3.connect(destination)) as preview:
            assert preview.execute("SELECT value FROM edits").fetchall() == [("committed",)]
            preview.execute("UPDATE edits SET value = 'preview'")
            preview.commit()
        live.rollback()
        assert live.execute("SELECT value FROM edits").fetchall() == [("committed",)]
