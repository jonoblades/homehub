import ipaddress
import logging
import math
import re
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlsplit


logger = logging.getLogger(__name__)
SUPPORTED_METHODS = frozenset({"http", "icmp", "dns"})
MAX_TIMEOUT_SECONDS = 60
MIN_INTERVAL_SECONDS = 5
MAX_INTERVAL_SECONDS = 24 * 60 * 60
_HOST_LABEL = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
_HTTP_PROBE_SCRIPT = """
import socket
import sys
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

class NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None

try:
    request = Request(sys.argv[1], headers={"User-Agent": "HomeHub-Monitor/0.2"})
    with build_opener(NoRedirectHandler()).open(
        request, timeout=float(sys.argv[2])
    ):
        print("online")
except HTTPError:
    print("online")
except URLError as error:
    reason = error.reason
    if isinstance(reason, (TimeoutError, socket.timeout)):
        print("timeout")
    elif isinstance(reason, ConnectionRefusedError):
        print("connection_refused")
    elif isinstance(reason, socket.gaierror):
        print("dns_error")
    else:
        print("connection_error")
except (TimeoutError, socket.timeout):
    print("timeout")
except ConnectionRefusedError:
    print("connection_refused")
except Exception:
    print("unexpected_error")
    sys.exit(1)
"""
_DNS_LOOKUP_SCRIPT = """
import socket
import sys

try:
    socket.getaddrinfo(sys.argv[1], None, type=socket.SOCK_STREAM)
except socket.gaierror:
    print("dns_error")
    sys.exit(1)
except OSError:
    print("dns_error")
    sys.exit(1)
print("online")
"""


@dataclass(frozen=True)
class CheckResult:
    status: str
    latency_ms: float | None
    error_code: str | None
    observed_at: str


class CheckConfigurationError(ValueError):
    pass


def run_check(method, address, timeout_seconds, interval_seconds):
    validate_check_configuration(method, address, timeout_seconds, interval_seconds)
    started = time.monotonic()

    try:
        if method == "http":
            status, error_code = _check_http(address, timeout_seconds)
        elif method == "icmp":
            status, error_code = _check_icmp(address, timeout_seconds)
        else:
            status, error_code = _check_dns(address, timeout_seconds)
    except Exception:
        logger.exception("Unexpected exception during %s network check", method)
        status, error_code = "unknown", "unexpected_error"

    return CheckResult(
        status=status,
        latency_ms=round((time.monotonic() - started) * 1000, 1),
        error_code=error_code,
        observed_at=datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace(
            "+00:00", "Z"
        ),
    )


def validate_check_configuration(method, address, timeout_seconds, interval_seconds):
    if not isinstance(method, str) or method not in SUPPORTED_METHODS:
        raise CheckConfigurationError("method must be http, icmp, or dns")
    if (
        isinstance(timeout_seconds, bool)
        or not isinstance(timeout_seconds, (int, float))
        or timeout_seconds <= 0
        or timeout_seconds > MAX_TIMEOUT_SECONDS
        or not math.isfinite(timeout_seconds)
    ):
        raise CheckConfigurationError(
            f"timeout_seconds must be greater than 0 and at most {MAX_TIMEOUT_SECONDS}"
        )
    if (
        isinstance(interval_seconds, bool)
        or not isinstance(interval_seconds, int)
        or interval_seconds < 1
    ):
        raise CheckConfigurationError("interval_seconds must be a positive integer")
    if not isinstance(address, str) or not address or address != address.strip():
        raise CheckConfigurationError(
            "address must be a non-empty string without surrounding whitespace"
        )
    if any(character.isspace() or ord(character) < 32 for character in address):
        raise CheckConfigurationError("address must not contain whitespace or control characters")

    if method == "http":
        try:
            parsed = urlsplit(address)
            hostname = parsed.hostname
            parsed.port
        except ValueError as error:
            raise CheckConfigurationError("address must be a valid HTTP or HTTPS URL") from error
        if (
            parsed.scheme.lower() not in {"http", "https"}
            or not parsed.netloc
            or hostname is None
            or parsed.username is not None
            or parsed.password is not None
            or len(address) > 2048
        ):
            raise CheckConfigurationError(
                "address must be a valid HTTP or HTTPS URL without credentials"
            )
        _validate_hostname(hostname)
    elif method == "dns":
        if "/" in address or "://" in address:
            raise CheckConfigurationError("DNS address must be a hostname, not a URL")
        _validate_hostname(address)
        try:
            ipaddress.ip_address(address)
        except ValueError:
            pass
        else:
            raise CheckConfigurationError("DNS address must be a hostname, not an IP address")
    else:
        _validate_hostname(address)


def _validate_hostname(hostname):
    if not hostname or len(hostname) > 253:
        raise CheckConfigurationError("address must contain a valid hostname or IP address")
    try:
        ipaddress.ip_address(hostname)
        return
    except ValueError:
        pass

    try:
        ascii_hostname = hostname.encode("idna").decode("ascii")
    except UnicodeError as error:
        raise CheckConfigurationError(
            "address must contain a valid hostname or IP address"
        ) from error
    if len(ascii_hostname) > 253 or not all(
        _HOST_LABEL.fullmatch(label) for label in ascii_hostname.rstrip(".").split(".")
    ):
        raise CheckConfigurationError("address must contain a valid hostname or IP address")


def _check_http(address, timeout_seconds):
    try:
        completed = subprocess.run(
            [
                sys.executable,
                "-c",
                _HTTP_PROBE_SCRIPT,
                address,
                str(timeout_seconds),
            ],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            shell=False,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return "offline", "timeout"
    result = completed.stdout.strip()
    if completed.returncode == 0 and result == "online":
        return "online", None
    if result in {
        "timeout",
        "connection_refused",
        "dns_error",
        "connection_error",
    }:
        return "offline", result
    return "unknown", "unexpected_error"


def _check_icmp(address, timeout_seconds):
    command = [
        "ping",
        "-n",
        "-c",
        "1",
        "-W",
        str(max(1, math.ceil(timeout_seconds))),
        "--",
        address,
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            shell=False,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return "offline", "timeout"
    except FileNotFoundError:
        return "unknown", "icmp_unsupported"
    if completed.returncode == 0:
        return "online", None
    return "offline", "icmp_unreachable"


def _check_dns(address, timeout_seconds):
    try:
        completed = subprocess.run(
            [sys.executable, "-c", _DNS_LOOKUP_SCRIPT, address],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            shell=False,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return "offline", "timeout"
    if completed.returncode == 0 and completed.stdout.strip() == "online":
        return "online", None
    if completed.stdout.strip() == "dns_error":
        return "offline", "dns_error"
    return "unknown", "unexpected_error"
