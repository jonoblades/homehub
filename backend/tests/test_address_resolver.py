import subprocess
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.monitor.address_resolver import (
    LinuxNeighbourResolver,
    normalize_mac_address,
    replace_target_ipv4,
    target_ipv4,
)


MAC = "aa:bb:cc:dd:ee:ff"
FIXED_TIME = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)


def runner_for(stdout="", returncode=0):
    return lambda *_args, **_kwargs: SimpleNamespace(
        stdout=stdout,
        stderr="",
        returncode=returncode,
    )


def test_normalizes_colon_and_hyphen_mac_addresses():
    assert normalize_mac_address("AA:BB:cc:DD:ee:FF") == MAC
    assert normalize_mac_address("AA-BB-CC-DD-EE-FF") == MAC


@pytest.mark.parametrize(
    "value",
    ["aabbccddeeff", "aa:bb:cc:dd:ee", "gg:bb:cc:dd:ee:ff", "aa:bb-cc:dd:ee:ff", None],
)
def test_rejects_malformed_mac_addresses(value):
    with pytest.raises(ValueError):
        normalize_mac_address(value)


def test_resolves_case_insensitive_mac_and_ignores_invalid_entries():
    calls = []

    def command_runner(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(
            stdout=(
                "not-an-ip dev eth0 lladdr aa:bb:cc:dd:ee:ff REACHABLE\n"
                "192.168.1.12 dev wlan0 lladdr AA:BB:CC:DD:EE:FF STALE\n"
                "192.168.1.13 dev wlan0 lladdr aa:bb:cc:dd:ee:01 INCOMPLETE\n"
                "192.168.1.14 dev eth0 lladdr aa:bb:cc:dd:ee:02 FAILED\n"
            ),
            stderr="",
            returncode=0,
        )

    resolver = LinuxNeighbourResolver(command_runner=command_runner, clock=lambda: FIXED_TIME)

    result = resolver.resolve(MAC)

    assert result.mac_address == MAC
    assert result.ip_address == "192.168.1.12"
    assert result.interface == "wlan0"
    assert result.resolution_status == "resolved"
    assert result.resolved_at == "2026-12-23T12:00:00Z"
    assert calls == [
        (
            ["ip", "-4", "neigh", "show"],
            {
                "capture_output": True,
                "text": True,
                "timeout": 5,
                "shell": False,
                "check": False,
            },
        )
    ]


def test_missing_or_ambiguous_neighbour_entries_are_unresolved():
    missing = LinuxNeighbourResolver(
        command_runner=runner_for("192.168.1.12 dev eth0 lladdr 00:11:22:33:44:55 REACHABLE"),
        clock=lambda: FIXED_TIME,
    ).resolve(MAC)
    ambiguous = LinuxNeighbourResolver(
        command_runner=runner_for(
            "192.168.1.12 dev eth0 lladdr aa:bb:cc:dd:ee:ff REACHABLE\n"
            "192.168.1.13 dev wlan0 lladdr aa:bb:cc:dd:ee:ff REACHABLE"
        ),
        clock=lambda: FIXED_TIME,
    ).resolve(MAC)

    assert missing.resolution_status == "unresolved"
    assert missing.ip_address is None
    assert missing.error_code == "not_found"
    assert ambiguous.resolution_status == "unresolved"
    assert ambiguous.ip_address is None
    assert ambiguous.error_code == "ambiguous_match"


@pytest.mark.parametrize(
    ("exception", "error_code"),
    [
        (FileNotFoundError("ip not found"), "discovery_unavailable"),
        (subprocess.TimeoutExpired("ip", 5), "discovery_timeout"),
        (OSError("execution failed"), "discovery_unavailable"),
    ],
)
def test_command_failures_return_structured_unresolved_result(exception, error_code):
    def fail(*_args, **_kwargs):
        raise exception

    result = LinuxNeighbourResolver(
        command_runner=fail,
        clock=lambda: FIXED_TIME,
    ).resolve(MAC)

    assert result.resolution_status == "unresolved"
    assert result.ip_address is None
    assert result.error_code == error_code


def test_nonzero_command_exit_and_invalid_mac_are_unresolved():
    failed = LinuxNeighbourResolver(
        command_runner=runner_for(returncode=1),
        clock=lambda: FIXED_TIME,
    ).resolve(MAC)
    invalid = LinuxNeighbourResolver(
        command_runner=runner_for(),
        clock=lambda: FIXED_TIME,
    ).resolve("not-a-mac")

    assert failed.error_code == "discovery_failed"
    assert invalid.error_code == "invalid_mac"


def test_looks_up_mac_for_ip_ignoring_unusable_entries():
    resolver = LinuxNeighbourResolver(
        command_runner=runner_for(
            "192.168.1.25 dev eth0 INCOMPLETE\n"
            "192.168.1.25 dev wlan0 lladdr 00:11:22:33:44:55 FAILED\n"
            "192.168.1.25 dev eth0 lladdr AA:BB:CC:DD:EE:FF STALE\n"
            "192.168.1.26 dev eth0 lladdr 00:11:22:33:44:66 REACHABLE\n"
        ),
        clock=lambda: FIXED_TIME,
    )

    result = resolver.lookup_mac("192.168.1.25")

    assert result.resolution_status == "resolved"
    assert result.mac_address == MAC
    assert result.ip_address == "192.168.1.25"
    assert result.interface == "eth0"


@pytest.mark.parametrize(
    ("stdout", "ip_address", "error_code"),
    [
        ("192.168.1.26 dev eth0 lladdr aa:bb:cc:dd:ee:ff REACHABLE", "192.168.1.25", "not_found"),
        (
            "192.168.1.25 dev eth0 lladdr aa:bb:cc:dd:ee:ff REACHABLE\n"
            "192.168.1.25 dev wlan0 lladdr 00:11:22:33:44:55 REACHABLE",
            "192.168.1.25",
            "ambiguous_match",
        ),
        ("", "printer.local", "invalid_ip"),
        ("", "fe80::1", "invalid_ip"),
    ],
)
def test_mac_lookup_does_not_guess(stdout, ip_address, error_code):
    result = LinuxNeighbourResolver(
        command_runner=runner_for(stdout),
        clock=lambda: FIXED_TIME,
    ).lookup_mac(ip_address)

    assert result.resolution_status == "unresolved"
    assert result.mac_address is None
    assert result.error_code == error_code


def test_mac_lookup_reports_command_failure():
    result = LinuxNeighbourResolver(
        command_runner=runner_for(returncode=1),
        clock=lambda: FIXED_TIME,
    ).lookup_mac("192.168.1.25")

    assert result.error_code == "discovery_failed"


@pytest.mark.parametrize(
    ("method", "address", "expected"),
    [
        ("icmp", "192.168.1.25", "192.168.1.25"),
        ("http", "http://192.168.1.25:8080/status", "192.168.1.25"),
        ("icmp", "printer.local", None),
        ("http", "http://printer.local/", None),
        ("icmp", "fe80::1", None),
        ("dns", "192.168.1.25", None),
    ],
)
def test_target_ipv4_only_accepts_ipv4_literals(method, address, expected):
    assert target_ipv4(method, address) == expected


def test_replace_target_ipv4_keeps_url_parts():
    assert replace_target_ipv4("icmp", "192.168.1.25", "192.168.1.26") == "192.168.1.26"
    assert (
        replace_target_ipv4("http", "https://192.168.1.25:8443/a?b=1#c", "10.0.0.2")
        == "https://10.0.0.2:8443/a?b=1#c"
    )
