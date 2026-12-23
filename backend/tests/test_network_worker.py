import sqlite3
from threading import Event, Thread

import pytest

from app.monitor.address_resolver import ResolutionResult
from app.monitor.checks import CheckResult
from app.monitor.worker import (
    MAX_INTERVAL_SECONDS,
    MIN_INTERVAL_SECONDS,
    MonitorWorker,
    initialize_default_targets,
    main,
)
from app.storage.database import Database, run_migrations
from app.storage.network_repository import NetworkRepository


@pytest.fixture
def repository(tmp_path):
    database = Database(tmp_path / "network.sqlite3")
    run_migrations(database)
    return NetworkRepository(database)


def add_target(repository, **changes):
    values = {
        "name": "External web",
        "kind": "internet",
        "address": "https://example.com/",
        "method": "http",
        "interval_seconds": 10,
        "timeout_seconds": 2,
    }
    values.update(changes)
    return repository.create_target(**values)


MAC = "aa:bb:cc:dd:ee:ff"


def add_device(repository, **changes):
    values = {
        "name": "Printer",
        "kind": "device",
        "address": "192.168.1.25",
        "method": "icmp",
        "interval_seconds": 10,
        "timeout_seconds": 2,
        "resolution_status": "unresolved",
    }
    values.update(changes)
    return repository.create_target(**values)


def add_learned_device(repository, **changes):
    values = {
        "mac_address": MAC,
        "resolved_ip": "192.168.1.25",
        "last_resolved_at": "2026-12-23T11:00:00Z",
        "resolution_status": "resolved",
    }
    values.update(changes)
    return add_device(repository, **values)


def result(status="online", observed_at="2026-12-23T12:00:00.000Z"):
    return CheckResult(status, 12.5, None, observed_at)


def resolution(ip_address, mac_address=MAC, status="resolved"):
    return ResolutionResult(
        mac_address=mac_address,
        ip_address=ip_address,
        interface="eth0" if status == "resolved" else None,
        resolution_status=status,
        resolved_at="2026-12-23T12:00:00Z",
        error_code=None if status == "resolved" else "not_found",
    )


def unresolved(ip_address=None, mac_address=None):
    return resolution(ip_address, mac_address=mac_address, status="unresolved")


class FakeResolver:
    def __init__(self, by_ip=(), by_mac=(), calls=None, on_lookup=None):
        self.by_ip = iter(by_ip)
        self.by_mac = iter(by_mac)
        self.calls = [] if calls is None else calls
        self.on_lookup = on_lookup

    def lookup_mac(self, ip_address):
        self.calls.append(("lookup_mac", ip_address))
        if self.on_lookup:
            self.on_lookup()
        return next(self.by_ip)

    def resolve(self, mac_address):
        self.calls.append(("resolve", mac_address))
        return next(self.by_mac)


def test_default_diagnostics_are_explicit_and_idempotent(repository):
    first = initialize_default_targets(repository)
    second = initialize_default_targets(repository)

    assert len(first) == 2
    assert second == []
    assert {(item["method"], item["kind"]) for item in first} == {
        ("http", "internet"),
        ("dns", "internet"),
    }
    assert len(repository.list_targets()) == 2


def test_default_initialization_cli_exits_after_seeding(tmp_path):
    database_path = tmp_path / "worker.sqlite3"

    assert main(["--database", str(database_path), "--initialize-defaults"]) == 0
    repository = NetworkRepository(Database(database_path))
    assert len(repository.list_targets()) == 2


def test_worker_runs_due_targets_persists_transition_and_preserves_last_success(
    repository,
):
    target = add_target(repository)
    clock = [100.0]
    statuses = iter(["online", "offline"])
    calls = []

    def checker(method, address, timeout, interval):
        calls.append((method, address, timeout, interval))
        return result(
            next(statuses),
            f"2026-12-23T12:00:{len(calls):02d}.000Z",
        )

    worker = MonitorWorker(repository, checker, monotonic=lambda: clock[0])

    assert worker.run_once() == 1
    assert worker.run_once() == 0
    assert repository.get_latest_check(target["id"])["status"] == "online"
    assert repository.get_latest_event(target["id"])["from_status"] == "unknown"
    assert repository.get_latest_event(target["id"])["to_status"] == "online"
    assert repository.get_last_successful_check(target["id"])["status"] == "online"

    clock[0] += 10
    assert worker.run_once() == 1
    assert repository.get_latest_check(target["id"])["status"] == "offline"
    assert repository.get_latest_event(target["id"])["from_status"] == "online"
    assert repository.get_latest_event(target["id"])["to_status"] == "offline"
    assert repository.get_last_successful_check(target["id"])["status"] == "online"
    assert calls == [("http", "https://example.com/", 2, 10)] * 2


def test_same_status_does_not_create_duplicate_transition_events(repository):
    target = add_target(repository)
    outputs = iter(
        [
            result("offline", "2026-12-23T12:00:00.000Z"),
            result("offline", "2026-12-23T12:00:10.000Z"),
        ]
    )
    clock = [0.0]
    worker = MonitorWorker(
        repository,
        checker=lambda *_args: next(outputs),
        monotonic=lambda: clock[0],
    )

    worker.run_once()
    clock[0] += 10
    worker.run_once()

    latest = repository.get_latest_event(target["id"])
    assert latest["from_status"] == "unknown"
    assert latest["to_status"] == "offline"
    with repository.database.connect() as connection:
        event_count = connection.execute(
            "SELECT COUNT(*) FROM monitor_events WHERE target_id = ?",
            (target["id"],),
        ).fetchone()[0]
    assert event_count == 1


def test_worker_restart_runs_target_without_duplicate_transition(repository):
    target = add_target(repository)
    outputs = iter(
        [
            result("online", "2026-12-23T12:00:00.000Z"),
            result("online", "2026-12-23T12:00:01.000Z"),
        ]
    )
    checker = lambda *_args: next(outputs)

    assert MonitorWorker(repository, checker).run_once() == 1
    assert MonitorWorker(repository, checker).run_once() == 1
    assert repository.get_latest_check(target["id"])["status"] == "online"
    with repository.database.connect() as connection:
        event_count = connection.execute(
            "SELECT COUNT(*) FROM monitor_events WHERE target_id = ?",
            (target["id"],),
        ).fetchone()[0]
    assert event_count == 1


@pytest.mark.parametrize(
    ("interval", "timeout"),
    [
        (MIN_INTERVAL_SECONDS - 1, 2),
        (MAX_INTERVAL_SECONDS + 1, 2),
        (MIN_INTERVAL_SECONDS, 61),
    ],
)
def test_worker_skips_unsafe_schedule_limits(repository, interval, timeout):
    target = add_target(
        repository,
        interval_seconds=interval,
        timeout_seconds=timeout,
    )
    calls = []
    worker = MonitorWorker(
        repository,
        checker=lambda *_args: calls.append(True),
    )

    assert worker.run_once() == 0
    assert calls == []
    assert repository.get_latest_check(target["id"]) is None


def test_worker_survives_database_busy_and_reschedules(repository):
    target = add_target(repository)
    clock = [0.0]
    calls = []

    def checker(*_args):
        calls.append(True)
        return result(observed_at=f"2026-12-23T12:00:{len(calls):02d}.000Z")

    original = repository.record_check_with_transition
    failures = [True]

    def transient_busy(**kwargs):
        if failures.pop() if failures else False:
            raise sqlite3.OperationalError("database is locked")
        return original(**kwargs)

    repository.record_check_with_transition = transient_busy
    worker = MonitorWorker(repository, checker, monotonic=lambda: clock[0])

    assert worker.run_once() == 0
    assert repository.get_latest_check(target["id"]) is None
    assert worker.run_once() == 0
    clock[0] += 10
    assert worker.run_once() == 1
    assert len(calls) == 2
    assert repository.get_latest_check(target["id"])["status"] == "online"


def test_worker_loop_stops_cleanly_and_checks_independently(repository):
    add_target(repository)
    clock = [0.0]
    calls = []

    class StopAfterTwoWaits:
        def __init__(self):
            self.waits = 0

        def is_set(self):
            return self.waits >= 2

        def wait(self, seconds):
            clock[0] += seconds
            self.waits += 1

    worker = MonitorWorker(
        repository,
        checker=lambda *_args: calls.append(True) or result(),
        monotonic=lambda: clock[0],
        poll_interval_seconds=1,
    )
    stop_event = StopAfterTwoWaits()

    worker.run_forever(stop_event)

    assert len(calls) == 1
    assert stop_event.waits == 2


def test_worker_pings_ip_then_learns_and_stores_mac_alongside_ip(repository):
    target = add_device(repository)
    calls = []
    worker = MonitorWorker(
        repository,
        checker=lambda method, address, *_args: (
            calls.append((method, address)) or result()
        ),
        monotonic=lambda: 0.0,
        address_resolver=FakeResolver(by_ip=[resolution("192.168.1.25")], calls=calls),
    )

    assert worker.run_once() == 1

    assert calls == [
        ("icmp", "192.168.1.25"),
        ("lookup_mac", "192.168.1.25"),
        ("icmp", "192.168.1.25"),
    ]
    stored = repository.get_target(target["id"])
    assert stored["address"] == "192.168.1.25"
    assert stored["mac_address"] == MAC
    assert stored["resolved_ip"] == "192.168.1.25"
    assert stored["resolution_status"] == "resolved"
    assert stored["last_resolved_at"] == "2026-12-23T12:00:00Z"


def test_failed_learning_keeps_checking_ip_and_retries_at_retry_interval(repository):
    target = add_device(repository, interval_seconds=60)
    clock = [0.0]
    calls = []
    worker = MonitorWorker(
        repository,
        checker=lambda method, address, *_args: (
            calls.append((method, address)) or result()
        ),
        monotonic=lambda: clock[0],
        address_resolver=FakeResolver(
            by_ip=[unresolved("192.168.1.25"), resolution("192.168.1.25")],
            calls=calls,
        ),
        discovery_retry_seconds=30,
    )

    assert worker.run_once() == 1
    stored = repository.get_target(target["id"])
    assert stored["mac_address"] is None
    assert stored["resolution_status"] == "unresolved"
    assert repository.get_latest_check(target["id"])["status"] == "online"

    clock[0] += 29
    worker.run_once()
    assert calls.count(("lookup_mac", "192.168.1.25")) == 1
    clock[0] += 1
    worker.run_once()
    assert calls.count(("lookup_mac", "192.168.1.25")) == 2
    assert repository.get_target(target["id"])["mac_address"] == MAC


def test_learning_continues_when_discovery_ping_raises(repository):
    target = add_device(repository)

    def checker(method, *_args):
        if method == "icmp" and not checker.pinged:
            checker.pinged = True
            raise OSError("ping unavailable")
        return result()

    checker.pinged = False
    worker = MonitorWorker(
        repository,
        checker=checker,
        monotonic=lambda: 0.0,
        address_resolver=FakeResolver(by_ip=[resolution("192.168.1.25")]),
    )

    worker.run_once()

    assert repository.get_target(target["id"])["mac_address"] == MAC


@pytest.mark.parametrize(
    ("method", "address", "moved_address"),
    [
        ("icmp", "192.168.1.25", "192.168.1.26"),
        ("http", "https://192.168.1.25:8443/status?x=1", "https://192.168.1.26:8443/status?x=1"),
    ],
)
def test_learned_mac_follows_device_to_new_ip(repository, method, address, moved_address):
    target = add_learned_device(repository, method=method, address=address, interval_seconds=60)
    clock = [0.0]
    checked = []
    resolver = FakeResolver(by_mac=[resolution("192.168.1.25"), resolution("192.168.1.26")])
    worker = MonitorWorker(
        repository,
        checker=lambda _method, checked_address, *_args: (
            checked.append(checked_address) or result()
        ),
        monotonic=lambda: clock[0],
        address_resolver=resolver,
        discovery_interval_seconds=30,
    )

    worker.run_once()
    clock[0] += 30
    worker.run_once()

    stored = repository.get_target(target["id"])
    assert resolver.calls == [("resolve", MAC), ("resolve", MAC)]
    assert stored["address"] == moved_address
    assert stored["resolved_ip"] == "192.168.1.26"
    assert stored["mac_address"] == MAC
    assert stored["resolution_status"] == "resolved"
    assert checked == [address, moved_address]


def test_failed_follow_preserves_ip_marks_stale_and_retries(repository):
    target = add_learned_device(repository, interval_seconds=60)
    clock = [0.0]
    checked = []
    resolver = FakeResolver(by_mac=[unresolved(mac_address=MAC), resolution("192.168.1.30")])
    worker = MonitorWorker(
        repository,
        checker=lambda _method, address, *_args: checked.append(address) or result(),
        monotonic=lambda: clock[0],
        address_resolver=resolver,
        discovery_retry_seconds=5,
    )

    assert worker.run_once() == 1
    stale = repository.get_target(target["id"])
    assert stale["address"] == "192.168.1.25"
    assert stale["resolved_ip"] == "192.168.1.25"
    assert stale["resolution_status"] == "stale"
    assert stale["last_resolved_at"] == "2026-12-23T11:00:00Z"

    clock[0] += 5
    worker.run_once()
    assert repository.get_target(target["id"])["address"] == "192.168.1.30"
    assert checked == ["192.168.1.25", "192.168.1.30"]


def test_three_consecutive_monitoring_failures_trigger_early_lookup(repository):
    add_learned_device(repository)
    clock = [0.0]
    resolver = FakeResolver(by_mac=[resolution("192.168.1.25")] * 2)
    worker = MonitorWorker(
        repository,
        checker=lambda *_args: result("offline"),
        monotonic=lambda: clock[0],
        address_resolver=resolver,
        discovery_interval_seconds=300,
        discovery_failure_threshold=3,
    )

    worker.run_once()
    for _ in range(2):
        clock[0] += 10
        worker.run_once()
    assert len(resolver.calls) == 1
    clock[0] += 10
    worker.run_once()

    assert len(resolver.calls) == 2


def test_hostname_devices_and_internet_targets_skip_discovery(repository):
    add_device(repository, address="printer.local", resolution_status=None)
    add_target(repository, address="http://192.168.1.1/")
    resolver = FakeResolver()
    worker = MonitorWorker(
        repository,
        checker=lambda *_args: result(),
        monotonic=lambda: 0.0,
        address_resolver=resolver,
    )

    assert worker.run_once() == 2
    assert resolver.calls == []


def test_discovery_result_is_discarded_when_user_changes_address(repository):
    target = add_device(repository)
    resolver = FakeResolver(
        by_ip=[resolution("192.168.1.25")],
        on_lookup=lambda: repository.update_target(target["id"], address="192.168.1.99"),
    )
    worker = MonitorWorker(
        repository,
        checker=lambda *_args: result(),
        monotonic=lambda: 0.0,
        address_resolver=resolver,
    )

    worker.run_once()

    stored = repository.get_target(target["id"])
    assert stored["address"] == "192.168.1.99"
    assert stored["mac_address"] is None
    assert repository.get_latest_check(target["id"]) is not None


def test_deleted_and_disabled_devices_release_all_scheduler_state(repository):
    target = add_device(repository)
    worker = MonitorWorker(
        repository,
        checker=lambda *_args: result(),
        monotonic=lambda: 0.0,
        address_resolver=FakeResolver(by_ip=[unresolved("192.168.1.25")]),
    )
    worker.run_once()
    assert target["id"] in worker._next_resolution_due

    repository.delete_target(target["id"])
    worker.run_once()

    for state in (
        worker._next_due,
        worker._intervals,
        worker._next_resolution_due,
        worker._consecutive_failures,
        worker._discovery_signatures,
    ):
        assert target["id"] not in state


def test_concurrent_worker_iterations_do_not_overlap_discovery(repository):
    add_device(repository)
    started = Event()
    release = Event()
    calls = []

    class BlockingResolver:
        def lookup_mac(self, ip_address):
            calls.append(ip_address)
            started.set()
            assert release.wait(timeout=2)
            return resolution(ip_address)

    worker = MonitorWorker(
        repository,
        checker=lambda *_args: result(),
        address_resolver=BlockingResolver(),
    )
    thread = Thread(target=worker.run_once)
    thread.start()
    assert started.wait(timeout=2)
    worker.run_once()
    release.set()
    thread.join(timeout=2)

    assert not thread.is_alive()
    assert len(calls) == 1


@pytest.mark.parametrize(
    "arguments",
    [
        ["--discovery-interval", "nan"],
        ["--discovery-retry", "inf"],
        ["--discovery-timeout", "0"],
        ["--discovery-failure-threshold", "0"],
    ],
)
def test_cli_rejects_invalid_discovery_settings(tmp_path, arguments):
    with pytest.raises(SystemExit) as error:
        main(["--database", str(tmp_path / "db.sqlite3"), *arguments])
    assert error.value.code == 2
