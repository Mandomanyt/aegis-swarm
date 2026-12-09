from __future__ import annotations

import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from app.models import WorldState


def default_db_path() -> Path:
    if os.getenv("VERCEL"):
        return Path(tempfile.gettempdir()) / "aegis_swarm.db"
    return Path(__file__).resolve().parent.parent / "aegis_swarm.db"


DB_PATH = default_db_path()


class StateStore:
    """Zero-config SQLite WAL persistence storing world snapshots plus normalized order & log tables."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path if db_path is not None else default_db_path()
        self._init_db()

    def _init_db(self) -> None:
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            try:
                conn.execute("PRAGMA journal_mode=WAL;")
            except sqlite3.OperationalError:
                pass
            conn.execute(
                "CREATE TABLE IF NOT EXISTS snapshots (id INTEGER PRIMARY KEY CHECK (id = 1), payload TEXT NOT NULL)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS orders ("
                "id TEXT PRIMARY KEY, target_node TEXT NOT NULL, supply_type TEXT NOT NULL, "
                "quantity INTEGER NOT NULL, fulfilled_qty INTEGER NOT NULL, status TEXT NOT NULL, "
                "priority TEXT NOT NULL, created_at TEXT NOT NULL)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS agent_messages ("
                "id TEXT PRIMARY KEY, timestamp TEXT NOT NULL, from_agent TEXT NOT NULL, "
                "to_agent TEXT NOT NULL, intent TEXT NOT NULL, summary TEXT NOT NULL)"
            )

    def save(self, world: WorldState) -> None:
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute(
                "INSERT INTO snapshots (id, payload) VALUES (1, ?) "
                "ON CONFLICT(id) DO UPDATE SET payload = excluded.payload",
                (world.model_dump_json(),),
            )
            for order in world.orders.values():
                conn.execute(
                    "INSERT INTO orders (id, target_node, supply_type, quantity, fulfilled_qty, status, priority, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(id) DO UPDATE SET fulfilled_qty = excluded.fulfilled_qty, status = excluded.status",
                    (
                        order.id,
                        order.target_node,
                        order.supply_type.value,
                        order.quantity,
                        order.fulfilled_qty,
                        order.status.value,
                        order.priority.value,
                        order.created_at.isoformat(),
                    ),
                )
            for msg in world.messages[:50]:
                conn.execute(
                    "INSERT OR IGNORE INTO agent_messages (id, timestamp, from_agent, to_agent, intent, summary) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (msg.id, msg.timestamp.isoformat(), msg.from_agent, msg.to_agent, msg.intent, msg.summary),
                )

    def load(self) -> WorldState | None:
        if not self.db_path.is_file():
            return None
        with closing(sqlite3.connect(self.db_path)) as conn:
            row = conn.execute("SELECT payload FROM snapshots WHERE id = 1").fetchone()
        if not row:
            return None
        return WorldState.model_validate_json(row[0])

    def count_orders(self) -> int:
        if not self.db_path.is_file():
            return 0
        with closing(sqlite3.connect(self.db_path)) as conn:
            row = conn.execute("SELECT COUNT(*) FROM orders").fetchone()
        return int(row[0]) if row else 0

    def clear(self) -> None:
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("DELETE FROM snapshots")
            conn.execute("DELETE FROM orders")
            conn.execute("DELETE FROM agent_messages")
