import sqlite3
from pathlib import Path

import pytest

from app.storage.database import Database, run_migrations
from app.storage.network_repository import NetworkRepository


@pytest.fixture
def repository(tmp_path):
    database = Database(tmp_path / "network.sqlite3")
    run_migrations(database)
    return NetworkRepository(database)


def test_migration_reruns_preserve_existing_data(tmp_path):
    database = Database(tmp_path / "network.sqlite3")
    migration_directory = tmp_path / "previous-migrations"
    migration_directory.mkdir()
    copy_migrations(
        migration_directory,
        "001_initial_network.sql",
        "002_mac_address_resolution.sql",
        "003_learned_mac_address.sql",
        "004_device_check_definitions.sql",
    )
    run_migrations(database, migration_directory)
    repository = NetworkRepository(database)
    target = repository.create_target(
        name="Router",
        kind="device",
        address="192.168.1.1",
        method="icmp",
        interval_seconds=30,
        timeout_seconds=5,
    )

    run_migrations(database)
    run_migrations(database)

    assert repository.get_target(target["id"])["name"] == "Router"
    with database.connect() as connection:
        versions = connection.execute(
            "SELECT version FROM schema_migrations ORDER BY version"
        ).fetchall()
    assert [row["version"] for row in versions] == [1, 2, 3, 4, 5, 6]


def copy_migrations(directory, *names):
    project_migrations = Path(__file__).parents[1] / "migrations"
    for name in names:
        (directory / name).write_text(
            (project_migrations / name).read_text(encoding="utf-8"),
            encoding="utf-8",
        )


def test_learned_mac_migration_converts_manual_mac_targets(tmp_path):
    database = Database(tmp_path / "legacy.sqlite3")
    migration_directory = tmp_path / "migrations"
    migration_directory.mkdir()
    copy_migrations(
        migration_directory,
        "001_initial_network.sql",
        "002_mac_address_resolution.sql",
    )
    run_migrations(database, migration_directory)
    rows = [
        ("static", "192.168.1.25", "static", None, None, None),
        ("mac-resolved", "aa:bb:cc:dd:ee:01", "mac", "aa:bb:cc:dd:ee:01",
         "192.168.1.40", "resolved"),
        ("mac-unresolved", "aa:bb:cc:dd:ee:02", "mac", "aa:bb:cc:dd:ee:02",
         None, "unresolved"),
    ]
    with database.connect() as connection:
        for target_id, address, mode, mac, ip, status in rows:
            connection.execute(
                """
                INSERT INTO monitor_targets (
                    id, name, kind, address, method, interval_seconds,
                    timeout_seconds, enabled, created_at, updated_at,
                    address_mode, mac_address, resolved_ip, resolution_status
                ) VALUES (?, ?, 'device', ?, 'icmp', 60, 5, 1, ?, ?, ?, ?, ?, ?)
                """,
                (target_id, target_id, address, "2026-12-23T12:00:00Z",
                 "2026-12-23T12:00:00Z", mode, mac, ip, status),
            )
    copy_migrations(migration_directory, "003_learned_mac_address.sql")

    run_migrations(database, migration_directory)
    run_migrations(database, migration_directory)

    repository = NetworkRepository(database)
    static = repository.get_target("static")
    resolved = repository.get_target("mac-resolved")
    unresolved = repository.get_target("mac-unresolved")
    assert "address_mode" not in static
    assert (static["address"], static["mac_address"], static["enabled"]) == (
        "192.168.1.25", None, 1
    )
    assert (resolved["address"], resolved["mac_address"], resolved["enabled"]) == (
        "192.168.1.40", "aa:bb:cc:dd:ee:01", 1
    )
    assert unresolved["enabled"] == 0
    assert unresolved["resolution_status"] == "unresolved"


def test_check_definition_migration_preserves_targets_history_and_events(tmp_path):
    database = Database(tmp_path / "legacy-checks.sqlite3")
    migration_directory = tmp_path / "migrations"
    migration_directory.mkdir()
    copy_migrations(
        migration_directory,
        "001_initial_network.sql",
        "002_mac_address_resolution.sql",
        "003_learned_mac_address.sql",
    )
    run_migrations(database, migration_directory)
    target_values = [
        (
            "legacy-icmp",
            "Legacy printer",
            "192.168.1.25",
            "icmp",
            5,
            0,
            "aa:bb:cc:dd:ee:ff",
        ),
        (
            "legacy-http",
            "Legacy web device",
            "https://printer.local/status",
            "http",
            61,
            1,
            None,
        ),
    ]
    target_snapshots = {}
    with database.connect() as connection:
        for target_id, name, address, method, timeout, enabled, mac in target_values:
            connection.execute(
                """
                INSERT INTO monitor_targets (
                    id, name, kind, address, method, interval_seconds,
                    timeout_seconds, enabled, created_at, updated_at,
                    mac_address, resolved_ip, last_resolved_at, resolution_status
                ) VALUES (?, ?, 'device', ?, ?, 60, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    target_id,
                    name,
                    address,
                    method,
                    timeout,
                    enabled,
                    "2026-12-23T12:00:00Z",
                    "2026-12-23T12:00:00Z",
                    mac,
                    "192.168.1.25" if mac else None,
                    "2026-12-23T11:00:00Z" if mac else None,
                    "resolved" if mac else None,
                ),
            )
        target_snapshots = {
            row["id"]: dict(row)
            for row in connection.execute(
                "SELECT * FROM monitor_targets ORDER BY id"
            ).fetchall()
        }
        connection.execute(
            """
            INSERT INTO monitor_checks (
                target_id, checked_at, status, latency_ms, error_code
            ) VALUES ('legacy-icmp', '2026-12-23T12:01:00Z', 'online', 12.5, NULL)
            """
        )
        connection.execute(
            """
            INSERT INTO monitor_checks (
                target_id, checked_at, status, latency_ms, error_code
            ) VALUES ('legacy-http', '2026-12-23T12:02:00Z', 'offline', 20, 'timeout')
            """
        )
        connection.execute(
            """
            INSERT INTO monitor_events (
                target_id, occurred_at, from_status, to_status
            ) VALUES ('legacy-icmp', '2026-12-23T12:01:00Z', 'unknown', 'online')
            """
        )
        original_check_ids = [
            row["id"]
            for row in connection.execute(
                "SELECT id FROM monitor_checks ORDER BY id"
            ).fetchall()
        ]
        original_event_ids = [
            row["id"]
            for row in connection.execute(
                "SELECT id FROM monitor_events ORDER BY id"
            ).fetchall()
        ]
    copy_migrations(migration_directory, "004_device_check_definitions.sql")

    run_migrations(database, migration_directory)
    run_migrations(database, migration_directory)

    repository = NetworkRepository(database)
    disabled = repository.get_target("legacy-icmp")
    learned = repository.get_target("legacy-icmp")
    icmp_check = repository.list_target_checks("legacy-icmp")
    http_check = repository.list_target_checks("legacy-http")
    with database.connect() as connection:
        observations = connection.execute(
            """
            SELECT id, target_id, checked_at, status, latency_ms, error_code,
                   check_definition_id
            FROM monitor_checks ORDER BY id
            """
        ).fetchall()
        events = connection.execute(
            """
            SELECT id, target_id, occurred_at, from_status, to_status
            FROM monitor_events
            """
        ).fetchall()
        migrated_targets = {
            row["id"]: dict(row)
            for row in connection.execute(
                "SELECT * FROM monitor_targets ORDER BY id"
            ).fetchall()
        }
        check_ids = [
            row["id"]
            for row in connection.execute(
                "SELECT id FROM monitor_checks ORDER BY id"
            ).fetchall()
        ]
        event_ids = [
            row["id"]
            for row in connection.execute(
                "SELECT id FROM monitor_events ORDER BY id"
            ).fetchall()
        ]
        versions = connection.execute(
            "SELECT version FROM schema_migrations ORDER BY version"
        ).fetchall()

    assert disabled["enabled"] == 0
    assert disabled["availability_rule"] == "any"
    assert learned["mac_address"] == "aa:bb:cc:dd:ee:ff"
    assert learned["resolved_ip"] == "192.168.1.25"
    for target_id, original in target_snapshots.items():
        migrated = migrated_targets[target_id]
        for key, value in original.items():
            if key != "availability_rule":
                assert migrated[key] == value
    assert len(icmp_check) == len(http_check) == 1
    assert (icmp_check[0]["type"], icmp_check[0]["enabled"]) == ("icmp", True)
    assert (icmp_check[0]["timeout_seconds"], icmp_check[0]["legacy"]) == (5, True)
    assert (http_check[0]["type"], http_check[0]["timeout_seconds"]) == ("http", 61)
    assert http_check[0]["config"] == {}
    assert [tuple(row[:6]) for row in observations] == [
        (
            original_check_ids[0],
            "legacy-icmp",
            "2026-12-23T12:01:00Z",
            "online",
            12.5,
            None,
        ),
        (
            original_check_ids[1],
            "legacy-http",
            "2026-12-23T12:02:00Z",
            "offline",
            20.0,
            "timeout",
        ),
    ]
    assert check_ids == original_check_ids
    assert [row["check_definition_id"] for row in observations] == [
        icmp_check[0]["id"],
        http_check[0]["id"],
    ]
    assert [tuple(row) for row in events] == [
        (
            original_event_ids[0],
            "legacy-icmp",
            "2026-12-23T12:01:00Z",
            "unknown",
            "online",
        )
    ]
    assert event_ids == original_event_ids
    assert [row["version"] for row in versions] == [1, 2, 3, 4]


def test_resolution_writes_are_ignored_after_concurrent_configuration_change(
    repository,
):
    target = repository.create_target(
        name="Printer",
        kind="device",
        address="192.168.1.25",
        method="icmp",
        interval_seconds=60,
        timeout_seconds=5,
        resolution_status="unresolved",
    )
    repository.update_target(target["id"], address="192.168.1.30")

    assert not repository.record_learned_mac(
        target["id"], "192.168.1.25", "aa:bb:cc:dd:ee:ff", "192.168.1.25", "t"
    )
    assert not repository.set_resolution_status(
        target["id"], "192.168.1.25", None, "unresolved"
    )
    assert repository.record_learned_mac(
        target["id"], "192.168.1.30", "aa:bb:cc:dd:ee:ff", "192.168.1.30", "t"
    )
    assert not repository.update_resolution(
        target["id"], "192.168.1.30", "00:11:22:33:44:55",
        "192.168.1.31", "192.168.1.31", "t2",
    )
    assert repository.set_resolution_status(
        target["id"], "192.168.1.30", "aa:bb:cc:dd:ee:ff", "stale"
    )

    stored = repository.get_target(target["id"])
    assert stored["address"] == "192.168.1.30"
    assert stored["mac_address"] == "aa:bb:cc:dd:ee:ff"
    assert stored["resolved_ip"] == "192.168.1.30"
    assert stored["resolution_status"] == "stale"


def test_legacy_worker_samples_link_to_definition_and_keep_aggregate_events(repository):
    target = repository.create_target(
        name="Printer",
        kind="device",
        address="192.168.1.25",
        method="icmp",
        interval_seconds=60,
        timeout_seconds=5,
    )
    check_id = repository.list_target_checks(target["id"])[0]["id"]

    repository.record_check_with_transition(
        target["id"],
        "online",
        "2026-12-23T12:00:00Z",
        latency_ms=12.5,
    )

    with repository.database.connect() as connection:
        observation = connection.execute(
            "SELECT check_definition_id FROM monitor_checks WHERE target_id = ?",
            (target["id"],),
        ).fetchone()
        events = connection.execute(
            "SELECT COUNT(*) FROM monitor_events WHERE target_id = ?",
            (target["id"],),
        ).fetchone()[0]
    assert observation["check_definition_id"] == check_id
    assert events == 1

    repository.update_target(
        target["id"],
        check_definitions=[
            {
                "type": "tcp",
                "enabled": True,
                "order": 0,
                "timeout_seconds": 2,
                "config": {"port": 9100},
            }
        ],
        availability_rule="all",
    )

    with repository.database.connect() as connection:
        assert connection.execute(
            "SELECT check_definition_id FROM monitor_checks WHERE target_id = ?",
            (target["id"],),
        ).fetchone()["check_definition_id"] is None
        assert connection.execute(
            "SELECT COUNT(*) FROM monitor_events WHERE target_id = ?",
            (target["id"],),
        ).fetchone()[0] == 1


def test_legacy_api_configuration_updates_its_single_check_definition(repository):
    target = repository.create_target(
        name="Printer",
        kind="device",
        address="192.168.1.25",
        method="icmp",
        interval_seconds=60,
        timeout_seconds=5,
    )
    original_check_id = repository.list_target_checks(target["id"])[0]["id"]

    repository.update_target(
        target["id"],
        method="http",
        address="https://printer.local/status",
        timeout_seconds=10,
    )

    check = repository.list_target_checks(target["id"])[0]
    assert check["id"] == original_check_id
    assert (check["type"], check["timeout_seconds"], check["legacy"]) == (
        "http",
        10,
        True,
    )


def test_migration_failure_rolls_back_schema_and_version(tmp_path):
    database = Database(tmp_path / "rollback.sqlite3")
    migrations_dir = tmp_path / "migrations"
    migrations_dir.mkdir()
    (migrations_dir / "001_initial.sql").write_text(
        "CREATE TABLE first_table (id INTEGER PRIMARY KEY);",
        encoding="utf-8",
    )
    (migrations_dir / "002_broken.sql").write_text(
        "CREATE TABLE second_table (id INTEGER PRIMARY KEY);\n"
        "THIS IS NOT SQL;",
        encoding="utf-8",
    )

    with pytest.raises(sqlite3.OperationalError):
        run_migrations(database, migrations_dir)

    with database.connect() as connection:
        tables = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        versions = connection.execute(
            "SELECT version FROM schema_migrations"
        ).fetchall()

    assert "first_table" in tables
    assert "second_table" not in tables
    assert [row["version"] for row in versions] == [1]


def test_check_definition_migration_failure_rolls_back_its_schema(tmp_path):
    database = Database(tmp_path / "check-rollback.sqlite3")
    migration_directory = tmp_path / "migrations"
    migration_directory.mkdir()
    copy_migrations(
        migration_directory,
        "001_initial_network.sql",
        "002_mac_address_resolution.sql",
        "003_learned_mac_address.sql",
    )
    run_migrations(database, migration_directory)
    (migration_directory / "004_broken_check_definitions.sql").write_text(
        (Path(__file__).parents[1] / "migrations" / "004_device_check_definitions.sql")
        .read_text(encoding="utf-8")
        + "\nTHIS IS NOT SQL;\n",
        encoding="utf-8",
    )

    with pytest.raises(sqlite3.OperationalError):
        run_migrations(database, migration_directory)

    with database.connect() as connection:
        tables = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        columns = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(monitor_targets)"
            ).fetchall()
        }
        versions = connection.execute(
            "SELECT version FROM schema_migrations ORDER BY version"
        ).fetchall()
    assert "monitor_target_checks" not in tables
    assert "availability_rule" not in columns
    assert [row["version"] for row in versions] == [1, 2, 3]


def test_target_constraints_and_foreign_keys(tmp_path):
    database = Database(tmp_path / "constraints.sqlite3")
    run_migrations(database)
    repository = NetworkRepository(database)

    with pytest.raises(sqlite3.IntegrityError):
        repository.create_target(
            name="",
            kind="device",
            address="192.168.1.1",
            method="icmp",
            interval_seconds=30,
            timeout_seconds=5,
        )

    with pytest.raises(sqlite3.IntegrityError):
        repository.create_target(
            name="Router",
            kind="device",
            address="192.168.1.1",
            method="ssh",
            interval_seconds=30,
            timeout_seconds=5,
        )

    with pytest.raises(sqlite3.IntegrityError):
        repository.record_check(
            "missing-target",
            "online",
            "2026-12-23T12:00:00Z",
        )


def test_crud_update_delete_and_cascade(repository):
    target = repository.create_target(
        name="NAS",
        kind="device",
        address="nas.local",
        method="http",
        interval_seconds=60,
        timeout_seconds=10,
        target_id="nas-id",
    )
    assert repository.get_target("nas-id") == target
    assert len(repository.list_targets()) == 1

    updated = repository.update_target(
        "nas-id",
        name="Home NAS",
        interval_seconds=120,
        enabled=False,
    )
    assert updated["name"] == "Home NAS"
    assert updated["interval_seconds"] == 120
    assert updated["enabled"] == 0

    repository.record_check(
        "nas-id",
        "online",
        "2026-12-23T12:00:00Z",
        latency_ms=12.5,
    )
    assert repository.delete_target("nas-id") is True
    assert repository.get_target("nas-id") is None
    assert repository.get_latest_check("nas-id") is None


def test_latest_check_retrieval_uses_checked_time_and_insert_order(repository):
    target = repository.create_target(
        name="External",
        kind="internet",
        address="https://example.com/",
        method="http",
        interval_seconds=60,
        timeout_seconds=10,
    )
    old_id = repository.record_check(
        target["id"],
        "offline",
        "2026-12-23T11:59:00Z",
        error_code="timeout",
    )
    latest_id = repository.record_check(
        target["id"],
        "online",
        "2026-12-23T12:00:00Z",
        latency_ms=23.4,
    )

    latest = repository.get_latest_check(target["id"])
    assert latest["id"] == latest_id
    assert latest["status"] == "online"
    assert latest["latency_ms"] == 23.4
    assert latest["error_code"] is None
    assert latest["id"] != old_id


def test_check_status_latency_and_event_constraints(repository):
    target = repository.create_target(
        name="DNS",
        kind="internet",
        address="example.com",
        method="dns",
        interval_seconds=60,
        timeout_seconds=5,
    )

    with pytest.raises(sqlite3.IntegrityError):
        repository.record_check(
            target["id"],
            "degraded",
            "2026-12-23T12:00:00Z",
        )
    with pytest.raises(sqlite3.IntegrityError):
        repository.record_check(
            target["id"],
            "online",
            "2026-12-23T12:00:00Z",
            latency_ms=-1,
        )
    with pytest.raises(sqlite3.IntegrityError):
        repository.record_event(
            target["id"],
            "2026-12-23T12:01:00Z",
            "online",
            "online",
        )

    repository.record_event(
        target["id"],
        "2026-12-23T12:01:00Z",
        "unknown",
        "offline",
    )
    assert repository.get_latest_event(target["id"])["to_status"] == "offline"
