from app.core.database import connect, migrate


def test_migration_is_repeatable_and_foreign_keys_are_enabled(tmp_path):
    connection = connect(tmp_path / "database" / "test.sqlite3")
    migrate(connection)
    migrate(connection)
    assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert connection.execute("SELECT version FROM schema_migrations").fetchone()[0] == 1
    connection.close()
