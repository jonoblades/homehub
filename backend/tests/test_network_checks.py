from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import socket
import subprocess
from threading import Thread

import pytest

from app.monitor.checks import (
    CheckConfigurationError,
    run_check,
)


class ResponseHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/success")
            self.end_headers()
        elif self.path == "/server-error":
            self.send_response(503)
            self.end_headers()
        else:
            self.send_response(200)
            self.end_headers()

    def log_message(self, *_args):
        pass


@pytest.fixture
def local_http_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), ResponseHandler)
    thread = Thread(target=server.serve_forever)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


@pytest.mark.parametrize("path", ["/success", "/server-error", "/redirect"])
def test_http_response_is_reachable_without_following_redirects(local_http_server, path):
    result = run_check("http", f"{local_http_server}{path}", 3, 60)

    assert result.status == "online"
    assert result.error_code is None
    assert result.latency_ms is not None
    assert result.observed_at.endswith("Z")


def test_http_process_timeout_is_a_structured_offline_result(monkeypatch):
    def timeout(*_args, **_kwargs):
        raise subprocess.TimeoutExpired("python", 1)

    monkeypatch.setattr("app.monitor.checks.subprocess.run", timeout)

    result = run_check("http", "http://example.test/", 1, 60)

    assert (result.status, result.error_code) == ("offline", "timeout")


def test_http_connection_refusal_is_a_structured_offline_result():
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    listener.close()

    result = run_check("http", f"http://127.0.0.1:{port}/", 2, 60)

    assert (result.status, result.error_code) == ("offline", "connection_refused")


def test_http_uses_shell_free_bounded_subprocess(monkeypatch):
    calls = []

    def run(command, **options):
        calls.append((command, options))
        return subprocess.CompletedProcess(command, 0, stdout="online\n", stderr="")

    monkeypatch.setattr("app.monitor.checks.subprocess.run", run)

    result = run_check("http", "https://example.test/health", 2.5, 60)

    assert (result.status, result.error_code) == ("online", None)
    command, options = calls[0]
    assert command[0]
    assert command[-2:] == ["https://example.test/health", "2.5"]
    assert options["shell"] is False
    assert options["timeout"] == 2.5


def test_icmp_uses_fixed_arguments_and_maps_success(monkeypatch):
    calls = []

    def run(command, **options):
        calls.append((command, options))
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("app.monitor.checks.subprocess.run", run)

    result = run_check("icmp", "192.0.2.1", 2, 60)

    assert (result.status, result.error_code) == ("online", None)
    command, options = calls[0]
    assert command == ["ping", "-n", "-c", "1", "-W", "2", "--", "192.0.2.1"]
    assert options["shell"] is False
    assert options["timeout"] == 2


def test_icmp_timeout_and_missing_ping_are_distinguishable(monkeypatch):
    def timeout(*_args, **_kwargs):
        raise subprocess.TimeoutExpired("ping", 1)

    monkeypatch.setattr("app.monitor.checks.subprocess.run", timeout)
    timed_out = run_check("icmp", "host.example", 1, 60)
    assert (timed_out.status, timed_out.error_code) == ("offline", "timeout")

    def unavailable(*_args, **_kwargs):
        raise FileNotFoundError("ping")

    monkeypatch.setattr("app.monitor.checks.subprocess.run", unavailable)
    unsupported = run_check("icmp", "host.example", 1, 60)
    assert (unsupported.status, unsupported.error_code) == ("unknown", "icmp_unsupported")


def test_dns_resolution_is_bounded_and_shell_free(monkeypatch):
    calls = []

    def run(command, **options):
        calls.append((command, options))
        return subprocess.CompletedProcess(command, 0, stdout="online\n", stderr="")

    monkeypatch.setattr("app.monitor.checks.subprocess.run", run)

    result = run_check("dns", "example.test", 2.5, 60)

    assert (result.status, result.error_code) == ("online", None)
    command, options = calls[0]
    assert command[0]  # The configured Python interpreter is used directly.
    assert command[-1] == "example.test"
    assert options["shell"] is False
    assert options["timeout"] == 2.5


def test_dns_failure_and_timeout_are_structured(monkeypatch):
    def failed(*_args, **_kwargs):
        return subprocess.CompletedProcess(["python"], 1, stdout="dns_error\n", stderr="")

    monkeypatch.setattr("app.monitor.checks.subprocess.run", failed)
    dns_error = run_check("dns", "example.test", 1, 60)
    assert (dns_error.status, dns_error.error_code) == ("offline", "dns_error")

    def timeout(*_args, **_kwargs):
        raise subprocess.TimeoutExpired("python", 1)

    monkeypatch.setattr("app.monitor.checks.subprocess.run", timeout)
    timed_out = run_check("dns", "example.test", 1, 60)
    assert (timed_out.status, timed_out.error_code) == ("offline", "timeout")


@pytest.mark.parametrize(
    ("method", "address", "timeout", "interval"),
    [
        ("unknown", "host.example", 1, 60),
        ([], "host.example", 1, 60),
        ("http", "ftp://example.test/", 1, 60),
        ("http", "https://user:pass@example.test/", 1, 60),
        ("icmp", "-n", 1, 60),
        ("icmp", "bad host", 1, 60),
        ("dns", "192.0.2.1", 1, 60),
        ("dns", "https://example.test/", 1, 60),
        ("http", "https://example.test/", 0, 60),
        ("http", "https://example.test/", 61, 60),
        ("http", "https://example.test/", 1, 0),
        ("http", "https://example.test/", True, 60),
    ],
)
def test_invalid_configuration_fails_before_check(method, address, timeout, interval):
    with pytest.raises(CheckConfigurationError):
        run_check(method, address, timeout, interval)


def test_unexpected_probe_exception_returns_unknown(monkeypatch):
    def unexpected(*_args, **_kwargs):
        raise RuntimeError("unexpected failure")

    monkeypatch.setattr("app.monitor.checks.subprocess.run", unexpected)

    result = run_check("dns", "example.test", 1, 60)

    assert (result.status, result.error_code) == ("unknown", "unexpected_error")
