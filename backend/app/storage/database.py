import sqlite3
from pathlib import Path
from datetime import datetime, timezone


DEFAULT_BUSY_TIMEOUT_MS = 5000


def utc_timestamp(value=None):
    if value is None:
        value = datetime.now(timezone.utc)
    if value.utcoffset() is None:
        raise ValueError("UTC timestamps require a timezone-aware datetime")
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class Database:
    def __init__(self, database_path, busy_timeout_ms=DEFAULT_BUSY_TIMEOUT_MS):
        self.database_path = str(database_path)
        self.busy_timeout_ms = busy_timeout_ms

    def connect(self):
        Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(
            self.database_path,
            timeout=self.busy_timeout_ms / 1000,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(f"PRAGMA busy_timeout = {int(self.busy_timeout_ms)}")
        connection.execute("PRAGMA journal_mode = DELETE")
        return connection


def run_migrations(database, migrations_dir=None):
    if not isinstance(database, Database):
        database = Database(database)

    if migrations_dir is None:
        migrations_dir = Path(__file__).resolve().parents[2] / "migrations"
    else:
        migrations_dir = Path(migrations_dir)

    connection = database.connect()
    try:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL UNIQUE,
                applied_at TEXT NOT NULL
            )
            """
        )
        applied = {
            row["version"]
            for row in connection.execute(
                "SELECT version FROM schema_migrations"
            ).fetchall()
        }

        migrations = sorted(
            path for path in migrations_dir.glob("*.sql") if path.is_file()
        )
        for migration_path in migrations:
            prefix = migration_path.name.split("_", 1)[0]
            version = int(prefix)
            if version in applied:
                continue

            migration_sql = migration_path.read_text(encoding="utf-8")
            name = migration_path.name.replace("'", "''")
            timestamp = utc_timestamp().replace("'", "''")
            connection.executescript(
                "BEGIN IMMEDIATE;\n"
                f"{migration_sql}\n"
                "INSERT INTO schema_migrations (version, name, applied_at) "
                f"VALUES ({version}, '{name}', '{timestamp}');\n"
                "COMMIT;"
            )
            applied.add(version)
    finally:
        connection.close()
