import socket
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread

import pytest

from app.providers._http_fetch import UnsafeDestination, _connect_public
from app.providers.external import ProviderError, RefreshPolicy
from app.providers.http_transport import fetch_http


@pytest.fixture
def upstream():
    slow_started = Event()
    stop = Event()
    paths = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            paths.append(self.path)
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "/exact")
                self.end_headers()
            elif self.path == "/rate-limit":
                self.send_error(429)
            else:
                self.send_response(200)
                self.end_headers()
                if self.path == "/slow":
                    slow_started.set()
                    try:
                        for _ in range(80):
                            if stop.wait(0.05):
                                break
                            self.wfile.write(b"x")
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                else:
                    self.wfile.write(b"x" * (17 if self.path == "/oversized" else 16))

        def log_message(self, format, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", paths, slow_started
        finally:
            stop.set()
            server.shutdown()
            thread.join()


def test_http_reads_at_most_the_configured_body_limit(upstream):
    base_url, _, _ = upstream
    policy = RefreshPolicy(1800, max_response_bytes=16)
    assert fetch_http(f"{base_url}/exact", policy=policy) == b"x" * 16
    with pytest.raises(ProviderError, match="^response_too_large$"):
        fetch_http(f"{base_url}/oversized", policy=policy)


def test_http_deadline_includes_slow_body_reads(upstream):
    base_url, _, slow_started = upstream
    policy = RefreshPolicy(1800, timeout_seconds=1)
    started = time.monotonic()
    with pytest.raises(ProviderError, match="^timeout$"):
        fetch_http(f"{base_url}/slow", policy=policy)
    assert slow_started.is_set()
    assert time.monotonic() - started < 3


def test_http_reports_failures_without_following_redirects(upstream):
    base_url, paths, _ = upstream
    policy = RefreshPolicy(1800)
    with pytest.raises(ProviderError, match="^http_error$"):
        fetch_http(f"{base_url}/redirect", policy=policy)
    with pytest.raises(ProviderError, match="^rate_limited$"):
        fetch_http(f"{base_url}/rate-limit", policy=policy)
    assert paths == ["/redirect", "/rate-limit"]


def test_public_transport_refuses_local_destination_even_with_proxy_configured(upstream, monkeypatch):
    base_url, paths, _ = upstream
    monkeypatch.setenv("http_proxy", base_url)
    monkeypatch.setenv("no_proxy", "")
    with pytest.raises(ProviderError, match="^unsafe_destination$"):
        fetch_http(f"{base_url}/exact", policy=RefreshPolicy(1800, public_only=True))
    assert paths == []


def test_public_connector_rejects_mixed_dns_answers_before_opening_a_socket(monkeypatch):
    def resolve(host, port, **kwargs):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("8.8.8.8", port)),
            (socket.AF_INET6, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("fd00::1", port, 0, 0)),
        ]

    def socket_forbidden(*args):
        pytest.fail("No connection should start when DNS includes a non-public answer")

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(socket, "socket", socket_forbidden)
    with pytest.raises(UnsafeDestination):
        _connect_public(("feed.example.org", 443), timeout=1)


def test_public_connector_uses_the_validated_numeric_address(monkeypatch):
    resolved = ("8.8.8.8", 443)
    socket_events = []

    class Connection:
        def settimeout(self, timeout):
            socket_events.append(timeout)

        def connect(self, address):
            socket_events.append(address)

    def resolve(host, port, **kwargs):
        assert (host, port) == ("feed.example.org", 443)
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", resolved)]

    connection = Connection()
    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(socket, "socket", lambda *_: connection)
    assert _connect_public(("feed.example.org", 443), timeout=2) is connection
    assert socket_events == [2, resolved]
