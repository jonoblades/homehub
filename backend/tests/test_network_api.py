from datetime import datetime, timezone

import pytest

from app import create_app
from app.monitor.checks import CheckResult
from app.monitor.worker import MonitorWorker
from app.services.network_service import NetworkService
from app.storage.database import Database, run_migrations
from app.storage.network_repository import NetworkRepository


@pytest.fixture
def api(tmp_path):
    database = Database(tmp_path / "network.sqlite3")
    run_migrations(database)
    repository = NetworkRepository(database)
    now = datetime(2026, 12, 23, 13, 0, tzinfo=timezone.utc)
    service = NetworkService(repository, clock=lambda: now)
    return create_app(network_service=service, database=database).test_client(), repository


def add_target(repository, **changes):
    values = {
        "name": "External web",
        "kind": "internet",
        "address": "https://example.com/",
        "method": "http",
        "interval_seconds": 60,
        "timeout_seconds": 10,
    }
    values.update(changes)
    return repository.create_target(**values)


def record(repository, target, status, checked_at, latency_ms=12.5):
    repository.record_check(
        target["id"],
        status,
        checked_at,
        latency_ms=latency_ms if status == "online" else None,
        error_code="connection_failed" if status == "offline" else None,
    )


def test_empty_database_returns_unknown_status_and_empty_devices(api):
    client, _repository = api

    status = client.get("/api/network/status")
    devices = client.get("/api/network/devices")

    assert status.status_code == 200
    assert status.get_json() == {
        "status": "unknown",
        "components": [],
        "checkedAt": None,
        "lastSuccessAt": None,
        "stale": False,
    }
    assert devices.status_code == 200
    assert devices.get_json() == {"devices": []}


def test_healthy_http_and_dns_disagreement_is_exposed(api):
    client, repository = api
    http = add_target(repository)
    dns = add_target(
        repository,
        name="External DNS",
        address="example.com",
        method="dns",
    )
    record(repository, http, "online", "2026-12-23T12:59:00Z")
    record(repository, dns, "offline", "2026-12-23T12:59:10Z")

    response = client.get("/api/network/status")

    assert response.status_code == 200
    data = response.get_json()
    assert data["status"] == "online"
    assert data["checkedAt"] == "2026-12-23T12:59:10Z"
    assert data["lastSuccessAt"] == "2026-12-23T12:59:00Z"
    assert data["stale"] is False
    assert {component["method"]: component["status"] for component in data["components"]} == {
        "http": "online",
        "dns": "offline",
    }


def test_api_reads_observation_persisted_by_worker(api):
    client, repository = api
    target = add_target(repository)
    worker = MonitorWorker(
        repository,
        checker=lambda *_args: CheckResult(
            "online",
            8.2,
            None,
            "2026-12-23T12:59:00Z",
        ),
    )

    assert worker.run_once() == 1
    data = client.get("/api/network/status").get_json()

    assert data["status"] == "online"
    assert data["components"][0]["id"] == target["id"]
    assert data["components"][0]["latencyMs"] == 8.2


def test_http_offline_is_not_overridden_by_successful_dns(api):
    client, repository = api
    http = add_target(repository)
    dns = add_target(
        repository,
        name="External DNS",
        address="example.com",
        method="dns",
    )
    record(repository, http, "offline", "2026-12-23T12:59:00Z")
    record(repository, dns, "online", "2026-12-23T12:59:10Z")

    data = client.get("/api/network/status").get_json()

    assert data["status"] == "offline"
    assert data["lastSuccessAt"] is None


def test_old_http_check_is_stale_and_preserves_last_success(api):
    client, repository = api
    http = add_target(repository)
    dns = add_target(
        repository,
        name="External DNS",
        address="example.com",
        method="dns",
    )
    record(repository, http, "online", "2026-12-23T12:50:00Z")
    record(repository, http, "offline", "2026-12-23T12:51:00Z")
    record(repository, dns, "online", "2026-12-23T12:59:00Z")

    data = client.get("/api/network/status").get_json()

    assert data["status"] == "stale"
    assert data["stale"] is True
    assert data["lastSuccessAt"] == "2026-12-23T12:50:00Z"
    assert next(item for item in data["components"] if item["method"] == "http")[
        "status"
    ] == "stale"


@pytest.mark.parametrize(
    ("checked_at", "expected_status"),
    [
        ("2026-12-23T12:58:20Z", "online"),
        ("2026-12-23T12:58:19Z", "stale"),
    ],
)
def test_freshness_boundary_includes_interval_timeout_and_tolerance(
    api, checked_at, expected_status
):
    client, repository = api
    http = add_target(repository)
    record(repository, http, "online", checked_at)

    data = client.get("/api/network/status").get_json()

    assert data["status"] == expected_status


def test_devices_return_latest_check_and_disabled_targets(api):
    client, repository = api
    device = add_target(
        repository,
        name="NAS",
        kind="device",
        address="nas.local",
        method="icmp",
    )
    disabled = add_target(
        repository,
        name="Disabled switch",
        kind="device",
        address="switch.local",
        method="icmp",
        enabled=False,
    )
    record(repository, device, "online", "2026-12-23T12:59:00Z")

    listing = client.get("/api/network/devices").get_json()["devices"]
    detail = client.get(f"/api/network/devices/{device['id']}")

    assert len(listing) == 2
    nas = next(item for item in listing if item["id"] == device["id"])
    assert nas["status"] == "online"
    assert nas["latencyMs"] == 12.5
    assert nas["checkedAt"] == "2026-12-23T12:59:00Z"
    assert detail.status_code == 200
    assert detail.get_json() == nas

    disabled_data = next(item for item in listing if item["id"] == disabled["id"])
    assert disabled_data["enabled"] is False
    assert disabled_data["status"] == "unknown"


def test_missing_device_returns_404(api):
    client, _repository = api

    response = client.get("/api/network/devices/missing-id")

    assert response.status_code == 404
    assert response.get_json() == {"error": "Network device not found"}


def test_old_device_check_is_marked_stale(api):
    client, repository = api
    device = add_target(
        repository,
        name="NAS",
        kind="device",
        address="nas.local",
        method="icmp",
    )
    record(repository, device, "offline", "2026-12-23T12:50:00Z")

    response = client.get(f"/api/network/devices/{device['id']}")

    assert response.status_code == 200
    assert response.get_json()["status"] == "stale"
    assert response.get_json()["stale"] is True
