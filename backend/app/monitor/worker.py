import argparse
from fcntl import LOCK_EX, LOCK_NB, flock
import ipaddress
import logging
from pathlib import Path
import signal
import sqlite3
from threading import Event, Lock
import time

from app.monitor.address_resolver import (
    DEFAULT_DISCOVERY_TIMEOUT_SECONDS,
    LinuxNeighbourResolver,
    MAX_DISCOVERY_TIMEOUT_SECONDS,
    ResolutionResult,
    normalize_mac_address,
    replace_target_ipv4,
    target_ipv4,
)
from app.monitor.checks import (
    MAX_INTERVAL_SECONDS,
    MAX_TIMEOUT_SECONDS,
    MIN_INTERVAL_SECONDS,
    CheckResult,
    run_check,
)
from app.monitor.provider_refresh import HouseholdRefresh, ProviderRefresher
from app.providers.rss import FeedConfigError, load_news_feeds
from app.storage.database import Database, run_migrations, utc_timestamp
from app.storage.network_repository import NetworkRepository
from app.storage.provider_cache_repository import ProviderCacheRepository
from app.storage.weather_settings_repository import WeatherSettingsRepository


logger = logging.getLogger(__name__)
DEFAULT_POLL_INTERVAL_SECONDS = 1
DEFAULT_DISCOVERY_INTERVAL_SECONDS = 300
DEFAULT_DISCOVERY_RETRY_SECONDS = 60
DEFAULT_DISCOVERY_FAILURE_THRESHOLD = 3
DEFAULT_TARGETS = (
    {
        "target_id": "homehub-default-external-http",
        "name": "External HTTP diagnostic",
        "kind": "internet",
        "address": "https://example.com/",
        "method": "http",
        "interval_seconds": 60,
        "timeout_seconds": 10,
    },
    {
        "target_id": "homehub-default-dns",
        "name": "External DNS diagnostic",
        "kind": "internet",
        "address": "example.com",
        "method": "dns",
        "interval_seconds": 60,
        "timeout_seconds": 10,
    },
)


def initialize_default_targets(repository):
    """Create missing external diagnostics without replacing user-edited targets."""
    created = []
    for target in DEFAULT_TARGETS:
        if repository.get_target(target["target_id"]) is None:
            created.append(repository.create_target(**target))
    return created


class MonitorWorker:
    def __init__(
        self,
        repository,
        checker=run_check,
        monotonic=time.monotonic,
        poll_interval_seconds=DEFAULT_POLL_INTERVAL_SECONDS,
        address_resolver=None,
        discovery_interval_seconds=DEFAULT_DISCOVERY_INTERVAL_SECONDS,
        discovery_retry_seconds=DEFAULT_DISCOVERY_RETRY_SECONDS,
        discovery_failure_threshold=DEFAULT_DISCOVERY_FAILURE_THRESHOLD,
        discovery_timeout_seconds=DEFAULT_DISCOVERY_TIMEOUT_SECONDS,
        household_refresh=None,
    ):
        if not 0 < poll_interval_seconds < float("inf"):
            raise ValueError("poll_interval_seconds must be greater than zero")
        if not (
            0 < discovery_interval_seconds <= MAX_INTERVAL_SECONDS
            and 0 < discovery_retry_seconds <= MAX_INTERVAL_SECONDS
        ):
            raise ValueError(
                f"Discovery intervals must be greater than 0 and at most "
                f"{MAX_INTERVAL_SECONDS} seconds"
            )
        if discovery_failure_threshold <= 0:
            raise ValueError("discovery_failure_threshold must be greater than zero")
        if not 0 < discovery_timeout_seconds <= MAX_DISCOVERY_TIMEOUT_SECONDS:
            raise ValueError(
                f"discovery_timeout_seconds must be greater than 0 and at most "
                f"{MAX_DISCOVERY_TIMEOUT_SECONDS}"
            )
        self.repository = repository
        self.checker = checker
        self.monotonic = monotonic
        self.poll_interval_seconds = poll_interval_seconds
        self.address_resolver = address_resolver or LinuxNeighbourResolver(
            timeout_seconds=discovery_timeout_seconds
        )
        self.discovery_interval_seconds = discovery_interval_seconds
        self.discovery_retry_seconds = discovery_retry_seconds
        self.discovery_failure_threshold = discovery_failure_threshold
        self.household_refresh = household_refresh
        self._next_due = {}
        self._intervals = {}
        self._next_resolution_due = {}
        self._consecutive_failures = {}
        self._discovery_signatures = {}
        self._resolving_targets = set()
        self._resolution_lock = Lock()

    def run_once(self):
        targets = self.repository.list_targets()
        now = self.monotonic()
        current_ids = {target["id"] for target in targets}
        tracked_ids = (
            set(self._next_due)
            | set(self._intervals)
            | set(self._next_resolution_due)
            | set(self._consecutive_failures)
            | set(self._discovery_signatures)
        )
        for target_id in tracked_ids - current_ids:
            self._forget(target_id)

        completed = 0
        for target in targets:
            target_id = target["id"]
            if not target["enabled"]:
                self._forget(target_id)
                continue

            interval = target["interval_seconds"]
            timeout = target["timeout_seconds"]
            if (
                isinstance(interval, bool)
                or not isinstance(interval, int)
                or not MIN_INTERVAL_SECONDS <= interval <= MAX_INTERVAL_SECONDS
                or isinstance(timeout, bool)
                or not isinstance(timeout, int)
                or not 1 <= timeout <= MAX_TIMEOUT_SECONDS
            ):
                logger.error("Skipping target %s with unsafe schedule limits", target_id)
                self._forget(target_id)
                continue

            ipv4 = (
                target_ipv4(target["method"], target["address"])
                if target["kind"] == "device"
                else None
            )
            if ipv4 is None:
                self._forget_discovery(target_id)
            else:
                signature = (target["address"], target["mac_address"])
                if self._discovery_signatures.get(target_id) != signature:
                    self._discovery_signatures[target_id] = signature
                    self._next_resolution_due[target_id] = now
                    self._consecutive_failures[target_id] = 0
                self._maybe_discover(target, ipv4, now)
                target = self.repository.get_target(target_id)
                if target is None or not target["enabled"]:
                    continue

            if self._intervals.get(target_id) != interval:
                self._intervals[target_id] = interval
                self._next_due[target_id] = now
            if now < self._next_due[target_id]:
                continue

            try:
                result = self.checker(
                    target["method"],
                    target["address"],
                    timeout,
                    interval,
                )
            except Exception:
                logger.exception("Network check failed unexpectedly for %s", target_id)
                result = CheckResult(
                    status="unknown",
                    latency_ms=None,
                    error_code="unexpected_error",
                    observed_at=utc_timestamp(),
                )

            if ipv4 is not None and target["mac_address"]:
                self._record_resolution_trigger(target_id, result.status)

            try:
                self.repository.record_check_with_transition(
                    target_id=target_id,
                    status=result.status,
                    checked_at=result.observed_at,
                    latency_ms=result.latency_ms,
                    error_code=result.error_code,
                )
                completed += 1
            except sqlite3.OperationalError:
                logger.exception("Could not persist check for %s", target_id)
            except Exception:
                logger.exception("Could not persist check for %s", target_id)
            finally:
                self._next_due[target_id] = self.monotonic() + interval

        return completed

    def _forget(self, target_id):
        self._next_due.pop(target_id, None)
        self._intervals.pop(target_id, None)
        self._forget_discovery(target_id)

    def _forget_discovery(self, target_id):
        self._next_resolution_due.pop(target_id, None)
        self._consecutive_failures.pop(target_id, None)
        self._discovery_signatures.pop(target_id, None)

    def _maybe_discover(self, target, ipv4, now):
        target_id = target["id"]
        with self._resolution_lock:
            if target_id in self._resolving_targets:
                return
            due = self._next_resolution_due.setdefault(target_id, now)
            if now < due:
                return
            self._resolving_targets.add(target_id)

        try:
            if target["mac_address"] is None:
                learned = self._learn_mac_address(target, ipv4)
            else:
                learned = self._follow_mac_address(target, ipv4)
            if learned:
                self._next_resolution_due[target_id] = (
                    self.monotonic() + self.discovery_interval_seconds
                )
                self._consecutive_failures[target_id] = 0
            else:
                self._mark_resolution_failure(target)
        except Exception:
            logger.exception("Address discovery failed unexpectedly for %s", target_id)
            self._mark_resolution_failure(target)
        finally:
            with self._resolution_lock:
                self._resolving_targets.discard(target_id)

    def _learn_mac_address(self, target, ipv4):
        # The ping only refreshes the neighbour table; a device that ignores
        # ICMP may still have answered ARP, so the lookup runs regardless.
        try:
            self.checker(
                "icmp",
                ipv4,
                target["timeout_seconds"],
                target["interval_seconds"],
            )
        except Exception:
            logger.warning("Discovery ping failed for %s", target["id"], exc_info=True)

        result = self._validated_result(self.address_resolver.lookup_mac(ipv4))
        if result.resolution_status != "resolved":
            return False
        if result.ip_address != ipv4:
            raise ValueError("Address resolver returned a different IP address")
        mac_address = normalize_mac_address(result.mac_address)
        if self.repository.record_learned_mac(
            target["id"],
            target["address"],
            mac_address,
            ipv4,
            result.resolved_at,
        ):
            self._discovery_signatures[target["id"]] = (target["address"], mac_address)
        return True

    def _follow_mac_address(self, target, ipv4):
        result = self._validated_result(
            self.address_resolver.resolve(target["mac_address"])
        )
        if result.resolution_status != "resolved":
            return False
        if normalize_mac_address(result.mac_address) != target["mac_address"]:
            raise ValueError("Address resolver returned a different MAC address")

        address = target["address"]
        if result.ip_address != ipv4:
            address = replace_target_ipv4(target["method"], address, result.ip_address)
        if self.repository.update_resolution(
            target["id"],
            target["address"],
            target["mac_address"],
            address,
            result.ip_address,
            result.resolved_at,
        ):
            self._discovery_signatures[target["id"]] = (address, target["mac_address"])
            if address != target["address"]:
                logger.info(
                    "Device %s moved from %s to %s",
                    target["id"],
                    ipv4,
                    result.ip_address,
                )
                self._next_due[target["id"]] = self.monotonic()
        return True

    @staticmethod
    def _validated_result(result):
        if not isinstance(result, ResolutionResult):
            raise TypeError("AddressResolver must return ResolutionResult")
        if result.resolution_status == "resolved" and (
            not isinstance(result.ip_address, str)
            or ipaddress.ip_address(result.ip_address).version != 4
            or not result.interface
            or not result.resolved_at
        ):
            raise ValueError("Address resolver returned an invalid resolution")
        return result

    def _mark_resolution_failure(self, target):
        target_id = target["id"]
        status = "stale" if target["mac_address"] else "unresolved"
        try:
            self.repository.set_resolution_status(
                target_id,
                target["address"],
                target["mac_address"],
                status,
            )
        except Exception:
            logger.exception("Could not persist address discovery failure for %s", target_id)
        self._next_resolution_due[target_id] = (
            self.monotonic() + self.discovery_retry_seconds
        )

    def _record_resolution_trigger(self, target_id, status):
        if status == "online":
            self._consecutive_failures[target_id] = 0
            return

        failures = self._consecutive_failures.get(target_id, 0) + 1
        self._consecutive_failures[target_id] = failures
        if failures >= self.discovery_failure_threshold:
            self._next_resolution_due[target_id] = self.monotonic()
            self._consecutive_failures[target_id] = 0

    def run_forever(self, stop_event=None):
        stop_event = stop_event or Event()
        while not stop_event.is_set():
            try:
                self.run_once()
            except Exception:
                logger.exception("Monitoring worker iteration failed")
            if self.household_refresh is not None and not stop_event.is_set():
                try:
                    self.household_refresh.run_once(stop_event)
                except Exception:
                    logger.exception("Household refresh iteration failed unexpectedly")
            stop_event.wait(self.poll_interval_seconds)


def _default_database_path():
    return Path(__file__).resolve().parents[2] / "instance" / "homehub.sqlite3"


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run HomeHub's independent monitor worker")
    parser.add_argument(
        "--database",
        type=Path,
        default=_default_database_path(),
        help="SQLite database path (default: backend/instance/homehub.sqlite3)",
    )
    parser.add_argument(
        "--initialize-defaults",
        action="store_true",
        help="idempotently seed the external HTTP and DNS diagnostic targets, then exit",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=DEFAULT_POLL_INTERVAL_SECONDS,
        help="seconds between scheduler scans (default: 1)",
    )
    parser.add_argument(
        "--discovery-interval",
        type=float,
        default=DEFAULT_DISCOVERY_INTERVAL_SECONDS,
        help="seconds between neighbour-table checks of a learned MAC (default: 300)",
    )
    parser.add_argument(
        "--discovery-retry",
        type=float,
        default=DEFAULT_DISCOVERY_RETRY_SECONDS,
        help="seconds before retrying failed MAC learning or lookup (default: 60)",
    )
    parser.add_argument(
        "--discovery-failure-threshold",
        type=int,
        default=DEFAULT_DISCOVERY_FAILURE_THRESHOLD,
        help="consecutive check failures before an early MAC lookup (default: 3)",
    )
    parser.add_argument(
        "--discovery-timeout",
        type=float,
        default=DEFAULT_DISCOVERY_TIMEOUT_SECONDS,
        help="seconds before a neighbour lookup times out (default: 5)",
    )
    args = parser.parse_args(argv)
    if not 0.1 <= args.poll_interval <= 60:
        parser.error("--poll-interval must be between 0.1 and 60 seconds")
    if not (
        0 < args.discovery_interval <= MAX_INTERVAL_SECONDS
        and 0 < args.discovery_retry <= MAX_INTERVAL_SECONDS
    ):
        parser.error(
            "--discovery-interval and --discovery-retry must be greater than 0 "
            f"and at most {MAX_INTERVAL_SECONDS} seconds"
        )
    if args.discovery_failure_threshold <= 0:
        parser.error("--discovery-failure-threshold must be positive")
    if not 0 < args.discovery_timeout <= MAX_DISCOVERY_TIMEOUT_SECONDS:
        parser.error(
            f"--discovery-timeout must be greater than 0 and at most "
            f"{MAX_DISCOVERY_TIMEOUT_SECONDS} seconds"
        )

    database_path = args.database.resolve()
    database = Database(database_path)
    repository = NetworkRepository(database)
    if args.initialize_defaults:
        run_migrations(database)
        initialize_default_targets(repository)
        return 0

    try:
        feeds = load_news_feeds()
    except FeedConfigError as error:
        logger.error("%s; continuing the worker without news feeds", error)
        feeds = ()
    household_refresh = HouseholdRefresh(
        ProviderRefresher(ProviderCacheRepository(database)),
        WeatherSettingsRepository(database),
        feeds,
    )

    stop_event = Event()
    def request_shutdown(_signum, _frame):
        stop_event.set()

    signal.signal(signal.SIGINT, request_shutdown)
    signal.signal(signal.SIGTERM, request_shutdown)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = database_path.with_name(database_path.name + ".worker.lock")
    with lock_path.open("a") as lock:
        try:
            flock(lock, LOCK_EX | LOCK_NB)
        except BlockingIOError:
            parser.error(f"a monitor worker is already running for {database_path}")
        run_migrations(database)
        MonitorWorker(
            repository,
            poll_interval_seconds=args.poll_interval,
            discovery_interval_seconds=args.discovery_interval,
            discovery_retry_seconds=args.discovery_retry,
            discovery_failure_threshold=args.discovery_failure_threshold,
            discovery_timeout_seconds=args.discovery_timeout,
            household_refresh=household_refresh,
        ).run_forever(stop_event)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
