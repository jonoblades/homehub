import ipaddress
import logging
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol
from urllib.parse import urlsplit, urlunsplit


logger = logging.getLogger(__name__)
DEFAULT_DISCOVERY_TIMEOUT_SECONDS = 5
MAX_DISCOVERY_TIMEOUT_SECONDS = 60
_MAC_ADDRESS = re.compile(
    r"^(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$|^(?:[0-9a-fA-F]{2}-){5}[0-9a-fA-F]{2}$"
)
_USABLE_NEIGHBOUR_STATES = {
    "DELAY",
    "NOARP",
    "PERMANENT",
    "PROBE",
    "REACHABLE",
    "STALE",
}


def normalize_mac_address(value):
    if not isinstance(value, str) or not _MAC_ADDRESS.fullmatch(value):
        raise ValueError("MAC address must contain six hexadecimal octets")
    return value.replace("-", ":").lower()


def target_ipv4(method, address):
    """Return the IPv4 literal a device check targets, or None for hostnames."""
    if not isinstance(address, str):
        return None
    host = address
    if method == "http":
        try:
            host = urlsplit(address).hostname
        except ValueError:
            return None
    elif method != "icmp":
        return None
    try:
        return str(ipaddress.IPv4Address(host))
    except (ValueError, TypeError):
        return None


def replace_target_ipv4(method, address, ip_address):
    """Swap the IPv4 host in an ICMP address or HTTP URL, keeping scheme/port/path."""
    if target_ipv4(method, address) is None:
        raise ValueError("address does not target an IPv4 literal")
    ip_address = str(ipaddress.IPv4Address(ip_address))
    if method == "icmp":
        return ip_address
    parsed = urlsplit(address)
    netloc = ip_address if parsed.port is None else f"{ip_address}:{parsed.port}"
    return urlunsplit(parsed._replace(netloc=netloc))


@dataclass(frozen=True)
class ResolutionResult:
    mac_address: str | None
    ip_address: str | None
    interface: str | None
    resolution_status: str
    resolved_at: str
    error_code: str | None = None


class AddressResolver(Protocol):
    def lookup_mac(self, ip_address: str) -> ResolutionResult:
        """Find the MAC address the neighbour table holds for an IPv4 address."""

    def resolve(self, mac_address: str) -> ResolutionResult:
        """Find the IPv4 address the neighbour table holds for a MAC address."""


class LinuxNeighbourResolver:
    """Passive lookups in the Linux IPv4 neighbour (ARP) table; never scans."""

    def __init__(
        self,
        timeout_seconds=DEFAULT_DISCOVERY_TIMEOUT_SECONDS,
        command_runner=subprocess.run,
        clock=None,
    ):
        if not 0 < timeout_seconds <= MAX_DISCOVERY_TIMEOUT_SECONDS:
            raise ValueError(
                f"timeout_seconds must be greater than 0 and at most "
                f"{MAX_DISCOVERY_TIMEOUT_SECONDS}"
            )
        self.timeout_seconds = timeout_seconds
        self.command_runner = command_runner
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def lookup_mac(self, ip_address):
        resolved_at = self._timestamp()
        try:
            normalized_ip = str(ipaddress.IPv4Address(ip_address))
        except (ValueError, TypeError):
            return self._unresolved(None, None, resolved_at, "invalid_ip")

        entries, error_code = self._read_entries()
        if error_code:
            return self._unresolved(None, normalized_ip, resolved_at, error_code)
        matches = {
            (mac, interface) for ip, interface, mac in entries if ip == normalized_ip
        }
        if len({mac for mac, _interface in matches}) > 1:
            return self._unresolved(None, normalized_ip, resolved_at, "ambiguous_match")
        if not matches:
            return self._unresolved(None, normalized_ip, resolved_at, "not_found")

        mac_address, interface = sorted(matches)[0]
        return ResolutionResult(
            mac_address=mac_address,
            ip_address=normalized_ip,
            interface=interface,
            resolution_status="resolved",
            resolved_at=resolved_at,
        )

    def resolve(self, mac_address):
        resolved_at = self._timestamp()
        try:
            normalized_mac = normalize_mac_address(mac_address)
        except ValueError:
            return self._unresolved(str(mac_address), None, resolved_at, "invalid_mac")

        entries, error_code = self._read_entries()
        if error_code:
            return self._unresolved(normalized_mac, None, resolved_at, error_code)
        matches = [
            (ip, interface) for ip, interface, mac in entries if mac == normalized_mac
        ]
        # A MAC seen at several IPs (or on several interfaces) is never guessed.
        if len(matches) > 1:
            return self._unresolved(normalized_mac, None, resolved_at, "ambiguous_match")
        if not matches:
            return self._unresolved(normalized_mac, None, resolved_at, "not_found")

        ip_address, interface = matches[0]
        return ResolutionResult(
            mac_address=normalized_mac,
            ip_address=ip_address,
            interface=interface,
            resolution_status="resolved",
            resolved_at=resolved_at,
        )

    def _read_entries(self):
        try:
            completed = self.command_runner(
                ["ip", "-4", "neigh", "show"],
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
                shell=False,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return [], "discovery_timeout"
        except OSError:
            logger.warning("Could not execute Linux neighbour-table lookup", exc_info=True)
            return [], "discovery_unavailable"
        except subprocess.SubprocessError:
            logger.warning("Linux neighbour-table lookup failed", exc_info=True)
            return [], "discovery_failed"

        if completed.returncode != 0:
            return [], "discovery_failed"
        return self._parse_entries(completed.stdout), None

    @staticmethod
    def _parse_entries(output):
        if not isinstance(output, str):
            return []

        entries = []
        for line in output.splitlines():
            fields = line.split()
            if not fields:
                continue
            try:
                address = str(ipaddress.IPv4Address(fields[0]))
                interface = fields[fields.index("dev") + 1]
                mac_address = normalize_mac_address(fields[fields.index("lladdr") + 1])
            except (ValueError, IndexError):
                continue

            if fields[-1].upper() in _USABLE_NEIGHBOUR_STATES and interface:
                entries.append((address, interface, mac_address))
        return entries

    def _timestamp(self):
        value = self.clock()
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace(
            "+00:00", "Z"
        )

    @staticmethod
    def _unresolved(mac_address, ip_address, resolved_at, error_code):
        return ResolutionResult(
            mac_address=mac_address,
            ip_address=ip_address,
            interface=None,
            resolution_status="unresolved",
            resolved_at=resolved_at,
            error_code=error_code,
        )
