from __future__ import annotations
import sqlite3
from pathlib import Path

def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA busy_timeout = 10000")
    return connection

def migrate(connection: sqlite3.Connection) -> None:
    migration_dir = Path(__file__).resolve().parents[1] / "database" / "migrations"
    applied = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations'")}
    if not applied:
        connection.execute("CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
        connection.commit()
    current = connection.execute("SELECT COALESCE(MAX(version),0) FROM schema_migrations").fetchone()[0]
    for migration in sorted(migration_dir.glob("*.sql")):
        version = int(migration.name.split("_", 1)[0])
        if version > current:
            connection.executescript(migration.read_text(encoding="utf-8"))
    connection.commit()
