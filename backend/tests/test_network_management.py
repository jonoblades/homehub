import uuid
from datetime import datetime, timezone

import pytest

from app import create_app
from app.monitor.address_resolver import ResolutionResult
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
    service = NetworkService(
        repository,
        clock=lambda: datetime(2026, 12, 23, 13, 0, tzinfo=timezone.utc),
    )
    return create_app(network_service=service, database=database).test_client(), repository


def valid_payload(**changes):
    payload = {
        "name": "Living room TV",
        "address": "192.168.1.25",
        "method": "icmp",
        "intervalSeconds": 60,
        "timeoutSeconds": 5,
    }
    payload.update(changes)
    return payload


def test_create_device_persists_configuration_and_worker_uses_it(api):
    client, repository = api

    response = client.post("/api/network/devices", json=valid_payload())

    assert response.status_code == 201
    device = response.get_json()
    assert device["name"] == "Living room TV"
    assert device["kind"] == "device"
    assert device["status"] == "unknown"
    assert device["enabled"] is True
    assert repository.get_target(device["id"])["address"] == "192.168.1.25"
    assert device["availabilityRule"] == "any"
    assert len(device["checks"]) == 1
    assert device["checks"][0]["type"] == "icmp"
    assert device["checks"][0]["timeoutSeconds"] == 5
    assert device["checks"][0]["config"] == {}

    checked_targets = []
    worker = MonitorWorker(
        repository,
        checker=lambda method, address, timeout, interval: _record_check(
            checked_targets,
            method,
            address,
            timeout,
            interval,
        ),
        address_resolver=FakeMacLookup(MAC),
    )

    assert worker.run_once() == 1
    # Discovery ping, then the scheduled availability check.
    assert checked_targets == [("icmp", "192.168.1.25", 5, 60)] * 2
    refreshed = client.get(f"/api/network/devices/{device['id']}").get_json()
    assert refreshed["status"] == "online"
    assert refreshed["macAddress"] == MAC
    assert refreshed["resolvedIp"] == "192.168.1.25"
    assert refreshed["checkDefinitionId"] == device["checks"][0]["id"]
    assert refreshed["resolutionStatus"] == "resolved"
    assert refreshed["lastResolvedAt"] == "2026-12-23T12:59:00Z"


MAC = "aa:bb:cc:dd:ee:ff"


class FakeMacLookup:
    def __init__(self, mac_address):
        self.mac_address = mac_address

    def lookup_mac(self, ip_address):
        return ResolutionResult(
            self.mac_address, ip_address, "eth0", "resolved", "2026-12-23T12:59:00Z"
        )


def _record_check(checked_targets, method, address, timeout, interval):
    checked_targets.append((method, address, timeout, interval))
    return CheckResult("online", 3.2, None, "2026-12-23T12:59:00Z")


def test_update_device_accepts_partial_changes_and_persists_them(api):
    client, repository = api
    created = client.post("/api/network/devices", json=valid_payload()).get_json()

    response = client.patch(
        f"/api/network/devices/{created['id']}",
        json={"name": "Updated TV", "enabled": False},
    )

    assert response.status_code == 200
    assert response.get_json()["name"] == "Updated TV"
    assert response.get_json()["enabled"] is False
    stored = repository.get_target(created["id"])
    assert stored["address"] == "192.168.1.25"
    assert stored["interval_seconds"] == 60


def test_create_and_read_multi_check_configuration(api):
    client, repository = api
    payload = {
        "name": "Network printer",
        "address": "192.168.1.25",
        "intervalSeconds": 60,
        "availabilityRule": "all",
        "checks": [
            {"type": "icmp", "timeoutSeconds": 2},
            {"type": "tcp", "timeoutSeconds": 3, "config": {"port": 9100}},
            {
                "type": "http",
                "enabled": False,
                "timeoutSeconds": 4,
                "config": {
                    "url": "http://192.168.1.25/status",
                    "expectedStatusCodes": [200, 204],
                },
            },
        ],
    }

    response = client.post("/api/network/devices", json=payload)

    assert response.status_code == 201
    created = response.get_json()
    assert created["method"] == "icmp"
    assert created["timeoutSeconds"] == 2
    assert created["availabilityRule"] == "all"
    assert [
        (check["type"], check["enabled"], check["order"], check["timeoutSeconds"])
        for check in created["checks"]
    ] == [
        ("icmp", True, 0, 2),
        ("tcp", True, 1, 3),
        ("http", False, 2, 4),
    ]
    assert created["checks"][1]["config"] == {"port": 9100}
    assert created["checks"][2]["config"] == {
        "url": "http://192.168.1.25/status",
        "expectedStatusCodes": [200, 204],
    }
    stored = repository.get_target(created["id"])
    assert stored["availability_rule"] == "all"
    assert [check["type"] for check in repository.list_target_checks(created["id"])] == [
        "icmp",
        "tcp",
        "http",
    ]
    reread = client.get(f"/api/network/devices/{created['id']}").get_json()
    assert reread["checks"] == created["checks"]
    assert reread["availabilityRule"] == "all"


def test_update_replaces_checks_and_keeps_old_api_configuration_compatible(api):
    client, repository = api
    created = client.post("/api/network/devices", json=valid_payload()).get_json()
    original_check_id = created["checks"][0]["id"]

    response = client.patch(
        f"/api/network/devices/{created['id']}",
        json={
            "availabilityRule": "all",
            "checks": [
                {
                    "type": "tcp",
                    "timeoutSeconds": 2,
                    "config": {"port": 443},
                }
            ],
        },
    )

    assert response.status_code == 200
    updated = response.get_json()
    assert updated["availabilityRule"] == "all"
    assert len(updated["checks"]) == 1
    assert updated["checks"][0]["type"] == "tcp"
    assert updated["checks"][0]["config"] == {"port": 443}
    assert updated["checks"][0]["id"] != original_check_id
    assert repository.list_target_checks(created["id"])[0]["type"] == "tcp"

    legacy_created = client.post(
        "/api/network/devices",
        json=valid_payload(name="Legacy printer"),
    ).get_json()
    legacy_patch = client.patch(
        f"/api/network/devices/{legacy_created['id']}",
        json={
            "method": "http",
            "address": "https://printer.local/status",
            "timeoutSeconds": 10,
        },
    )

    assert legacy_patch.status_code == 200
    legacy = legacy_patch.get_json()
    assert legacy["checks"][0]["type"] == "http"
    assert legacy["checks"][0]["timeoutSeconds"] == 10
    assert legacy["checks"][0]["config"] == {
        "url": "https://printer.local/status",
        "expectedStatusCodes": [200],
    }
    assert legacy["availabilityRule"] == "any"


@pytest.mark.parametrize(
    ("extra", "field"),
    [
        ({"availabilityRule": "some"}, "availabilityRule"),
        ({"availabilityRule": []}, "availabilityRule"),
        ({"checks": {}}, "checks"),
        ({"checks": [{"type": []}]}, "checks.0.type"),
        ({"checks": [{"type": "tcp", "config": {"port": 0}}]}, "checks.0.config.port"),
        (
            {"checks": [{"type": "tcp", "config": {"port": 65536}}]},
            "checks.0.config.port",
        ),
        (
            {"checks": [{"type": "http", "config": {"url": "ftp://printer.local"}}]},
            "checks.0.config.url",
        ),
        (
            {
                "checks": [
                    {
                        "type": "http",
                        "config": {"url": "http://user:pass@printer.local"},
                    }
                ]
            },
            "checks.0.config.url",
        ),
        (
            {
                "checks": [
                    {
                        "type": "http",
                        "config": {"url": "http://other-device.local/status"},
                    }
                ]
            },
            "checks.0.config.url",
        ),
        (
            {
                "checks": [
                    {
                        "type": "http",
                        "config": {
                            "url": "http://printer.local",
                            "expectedStatusCodes": [],
                        },
                    }
                ]
            },
            "checks.0.config.expectedStatusCodes",
        ),
        (
            {
                "checks": [
                    {"type": "tcp", "config": {"port": 9100}},
                    {"type": "tcp", "config": {"port": 9100}},
                ]
            },
            "checks.1",
        ),
        (
            {
                "checks": [
                    {"type": "icmp", "timeoutSeconds": 2}
                    for _ in range(9)
                ]
            },
            "checks",
        ),
    ],
)
def test_create_rejects_invalid_check_definitions(api, extra, field):
    client, repository = api
    payload = {
        "name": "Network printer",
        "address": "192.168.1.25",
        "intervalSeconds": 60,
        **extra,
    }

    response = client.post("/api/network/devices", json=payload)

    assert response.status_code == 400
    assert field in response.get_json()["fields"]
    assert repository.list_targets() == []


def test_delete_device_removes_target_and_cascades_observations(api):
    client, repository = api
    created = client.post("/api/network/devices", json=valid_payload()).get_json()
    repository.record_check(
        created["id"],
        "online",
        "2026-12-23T12:59:00Z",
    )
    repository.record_event(
        created["id"],
        "2026-12-23T12:59:00Z",
        "unknown",
        "online",
    )

    response = client.delete(f"/api/network/devices/{created['id']}")

    assert response.status_code == 200
    assert response.get_json() == {"deleted": True}
    assert repository.get_target(created["id"]) is None
    with repository.database.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM monitor_checks").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM monitor_events").fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM monitor_target_checks"
        ).fetchone()[0] == 0


def test_new_devices_expose_mac_learning_state(api):
    client, _repository = api

    ip_device = client.post("/api/network/devices", json=valid_payload()).get_json()
    named = client.post(
        "/api/network/devices",
        json=valid_payload(address="printer.local"),
    ).get_json()

    assert ip_device["macAddress"] is None
    assert ip_device["resolvedIp"] is None
    assert ip_device["resolutionStatus"] == "unresolved"
    assert "addressMode" not in ip_device
    assert named["resolutionStatus"] is None


def test_learned_mac_is_kept_for_same_ip_and_cleared_for_new_ip(api):
    client, repository = api
    created = client.post("/api/network/devices", json=valid_payload()).get_json()
    repository.record_learned_mac(
        created["id"], "192.168.1.25", MAC, "192.168.1.25", "2026-12-23T12:59:00Z"
    )

    renamed = client.patch(
        f"/api/network/devices/{created['id']}",
        json={"name": "Printer", "method": "http", "address": "http://192.168.1.25/"},
    ).get_json()
    assert renamed["macAddress"] == MAC
    assert renamed["resolutionStatus"] == "resolved"

    moved = client.patch(
        f"/api/network/devices/{created['id']}",
        json={"address": "http://192.168.1.30/"},
    ).get_json()
    assert moved["macAddress"] is None
    assert moved["resolvedIp"] is None
    assert moved["lastResolvedAt"] is None
    assert moved["resolutionStatus"] == "unresolved"


def test_partial_update_does_not_overwrite_worker_followed_address(api):
    client, repository = api
    created = client.post("/api/network/devices", json=valid_payload()).get_json()
    repository.record_learned_mac(
        created["id"], "192.168.1.25", MAC, "192.168.1.25", "2026-12-23T12:59:00Z"
    )
    original_get_target = repository.get_target

    def get_target_then_worker_moves_device(target_id):
        target = original_get_target(target_id)
        repository.update_resolution(
            target_id, "192.168.1.25", MAC, "192.168.1.26", "192.168.1.26", "t"
        )
        return target

    repository.get_target = get_target_then_worker_moves_device
    try:
        client.patch(f"/api/network/devices/{created['id']}", json={"name": "Printer"})
    finally:
        repository.get_target = original_get_target

    stored = repository.get_target(created["id"])
    assert stored["name"] == "Printer"
    assert stored["address"] == "192.168.1.26"
    assert stored["mac_address"] == MAC


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"method": "dns"}, "method"),
        ({"method": []}, "method"),
        ({"intervalSeconds": 4}, "intervalSeconds"),
        ({"intervalSeconds": True}, "intervalSeconds"),
        ({"timeoutSeconds": 0}, "timeoutSeconds"),
        ({"timeoutSeconds": None}, "timeoutSeconds"),
        ({"name": "   "}, "name"),
        ({"address": "https://user:pass@example.com/"}, "address"),
        ({"address": "ftp://example.com/"}, "address"),
        ({"address": None}, "address"),
        ({"enabled": "false"}, "enabled"),
        ({"kind": "internet"}, "kind"),
    ],
)
def test_create_rejects_invalid_fields_with_structured_errors(api, changes, field):
    client, repository = api

    response = client.post("/api/network/devices", json=valid_payload(**changes))

    assert response.status_code == 400
    body = response.get_json()
    assert body["error"] == "Network device validation failed"
    assert field in body["fields"]
    assert repository.list_targets() == []


def test_update_rejects_invalid_values_without_changing_configuration(api):
    client, repository = api
    created = client.post("/api/network/devices", json=valid_payload()).get_json()

    response = client.patch(
        f"/api/network/devices/{created['id']}",
        json={"intervalSeconds": 86401},
    )

    assert response.status_code == 400
    assert "intervalSeconds" in response.get_json()["fields"]
    assert repository.get_target(created["id"])["interval_seconds"] == 60


@pytest.mark.parametrize(
    "field",
    ["macAddress", "resolvedIp", "resolutionStatus", "lastResolvedAt", "addressMode"],
)
def test_learned_and_removed_fields_cannot_be_submitted(api, field):
    client, repository = api

    response = client.post(
        "/api/network/devices",
        json=valid_payload(**{field: "aa:bb:cc:dd:ee:ff"}),
    )

    assert response.status_code == 400
    assert field in response.get_json()["fields"]
    assert repository.list_targets() == []


def test_mutations_require_json_objects(api):
    client, _repository = api

    response = client.post(
        "/api/network/devices",
        data="not-json",
        content_type="application/json",
    )

    assert response.status_code == 400
    assert response.get_json() == {"error": "Request body must be a JSON object"}


def test_missing_device_returns_404_for_update_and_delete(api):
    client, _repository = api

    update = client.patch("/api/network/devices/missing", json={"name": "New name"})
    delete = client.delete("/api/network/devices/missing")

    assert update.status_code == 404
    assert delete.status_code == 404
    assert update.get_json() == {"error": "Network device not found"}


def test_internet_diagnostics_cannot_be_changed_or_deleted_through_device_api(api):
    client, repository = api
    diagnostic = repository.create_target(
        name="External HTTP",
        kind="internet",
        address="https://example.com/",
        method="http",
        interval_seconds=60,
        timeout_seconds=10,
        target_id="external-http",
    )

    update = client.patch(
        f"/api/network/devices/{diagnostic['id']}",
        json={"name": "Changed"},
    )
    delete = client.delete(f"/api/network/devices/{diagnostic['id']}")

    assert update.status_code == 404
    assert delete.status_code == 404
    assert repository.get_target(diagnostic["id"])["name"] == "External HTTP"


def test_duplicate_generated_id_returns_conflict(api, monkeypatch):
    client, _repository = api
    first = client.post("/api/network/devices", json=valid_payload()).get_json()
    monkeypatch.setattr(
        "app.storage.network_repository.uuid.uuid4",
        lambda: uuid.UUID(first["id"]),
    )

    response = client.post("/api/network/devices", json=valid_payload(name="Duplicate"))

    assert response.status_code == 409
    assert response.get_json() == {
        "error": "A network device with this ID already exists"
    }


def test_mutations_from_non_loopback_addresses_are_forbidden(api):
    client, repository = api

    response = client.post(
        "/api/network/devices",
        json=valid_payload(),
        environ_base={"REMOTE_ADDR": "192.0.2.10"},
    )

    assert response.status_code == 403
    assert repository.list_targets() == []
    assert "localhost" in response.get_json()["error"]
