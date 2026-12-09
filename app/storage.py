from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from app.models import WorldState

DB_PATH = Path(__file__).resolve().parent.parent / "aegis_swarm.db"


class StateStore:
    """Zero-config SQLite persistence for WorldState snapshots."""

    def __init__(self, db_path: Path = DB_PATH) -> None:
        self.db_path = db_path
        self._init_db()

    def _init_db(self) -> None:
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS snapshots (id INTEGER PRIMARY KEY CHECK (id = 1), payload TEXT NOT NULL)"
            )

    def save(self, world: WorldState) -> None:
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute(
                "INSERT INTO snapshots (id, payload) VALUES (1, ?) "
                "ON CONFLICT(id) DO UPDATE SET payload = excluded.payload",
                (world.model_dump_json(),),
            )

    def load(self) -> WorldState | None:
        if not self.db_path.is_file():
            return None
        with closing(sqlite3.connect(self.db_path)) as conn:
            row = conn.execute("SELECT payload FROM snapshots WHERE id = 1").fetchone()
        if not row:
            return None
        return WorldState.model_validate_json(row[0])

    def clear(self) -> None:
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("DELETE FROM snapshots")
